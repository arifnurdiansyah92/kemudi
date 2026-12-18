"""Contract and intake files (PDF, DOCX, XLSX, CSV) to text and numbered sections."""

import io
import re
from collections import Counter

from pydantic import BaseModel


class Section(BaseModel):
    ref: str
    title: str
    text: str


def extract_text(filename: str, data: bytes) -> str:
    name = filename.lower()
    if name.endswith(".pdf"):
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    if name.endswith(".docx"):
        from docx import Document

        doc = Document(io.BytesIO(data))
        lines = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            for row in table.rows:
                lines.append(" | ".join(c.text.strip() for c in row.cells))
        return "\n".join(lines)
    if name.endswith(".xlsx"):
        return _xlsx_text(data)
    if name.endswith(".csv"):
        import csv

        text = data.decode("utf-8-sig", errors="replace")
        return _rows_text(list(csv.reader(io.StringIO(text))))
    raise ValueError(
        f"unsupported file type: {filename} (PDF, DOCX, XLSX or CSV only)"
    )


# A requirements sheet is a few hundred rows; past this the model is better
# served by splitting the file than by a truncated prompt it cannot see.
MAX_SHEET_ROWS = 500


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return " ".join(str(v).split())


def _rows_text(rows: list[list]) -> str:
    """Spreadsheet rows to one line per row, each value named by its header.

    "Fitur: Login; Prioritas: Tinggi" keeps the column meaning that a bare
    "Login | Tinggi" loses once the header row is far above it."""
    cleaned = [[_cell(v) for v in row] for row in rows]
    cleaned = [r for r in cleaned if any(r)]
    if not cleaned:
        return ""
    header, body = cleaned[0], cleaned[1:]
    lines = []
    for row in body[:MAX_SHEET_ROWS]:
        pairs = []
        for i, v in enumerate(row):
            if not v:
                continue
            key = header[i] if i < len(header) and header[i] else ""
            pairs.append(f"{key}: {v}" if key else v)
        lines.append("- " + "; ".join(pairs))
    if not body:
        lines.append("- " + "; ".join(v for v in header if v))
    if len(body) > MAX_SHEET_ROWS:
        lines.append(f"(+{len(body) - MAX_SHEET_ROWS} more rows not shown)")
    return "\n".join(lines)


def _xlsx_text(data: bytes) -> str:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:  # zipfile/openpyxl raise many types on bad files
        raise ValueError(f"could not read the Excel file: {e}") from e
    parts = []
    try:
        for ws in wb.worksheets:
            if ws.sheet_state != "visible":
                continue
            # Keep only filled rows, so formatted-but-empty rows cost nothing.
            rows = [
                list(r)
                for r in ws.iter_rows(values_only=True)
                if any(v is not None and str(v).strip() for v in r)
            ]
            text = _rows_text(rows)
            if text:
                parts.append(f"## {ws.title}\n{text}")
    finally:
        wb.close()
    return "\n\n".join(parts)


# OCR on scanned contracts reads a capital I as a lowercase l. No Indonesian
# or English word starts with "ln", so "lntegrasi" is always "Integrasi".
_OCR_FIXES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bln(?=[a-z])"), "In"),
    (re.compile(r"\bTennin\b"), "Termin"),
    (re.compile(r"\bORIS\b"), "QRIS"),
    (re.compile(r"(\d) \.(\d{3})"), r"\1.\2"),  # "Rp 35 .000.000"
]


def normalize(text: str) -> str:
    for pattern, repl in _OCR_FIXES:
        text = pattern.sub(repl, text)
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)  # hyphenated line breaks
    text = re.sub(r"[ \t]+", " ", text)
    return "\n".join(line.strip() for line in text.splitlines())


def _drop_page_headers(lines: list[str]) -> list[str]:
    """Running headers repeat on every page, with OCR noise in each copy."""
    keys = Counter(line[:24].lower() for line in lines if len(line) > 30)
    return [l for l in lines if not (len(l) > 30 and keys[l[:24].lower()] >= 3)]


_HEADING = re.compile(r"^[A-Z0-9&/(),.\- ]{6,70}$")


def _is_heading(line: str) -> bool:
    words = [w for w in line.split() if re.search(r"[A-Z]{2,}", w)]
    return bool(_HEADING.match(line)) and len(words) >= 2 and not re.search(
        r"\d{3}", line
    )


# "PASAL 4", "Pasal 4.", "BAB II", "Article 3 Payment": the number people cite.
_ARTICLE = re.compile(
    r"^(?P<number>(?:pasal|bab|article|chapter|section)\s+(?:\d{1,3}|[IVXLC]{1,7}))\b"
    r"\s*[.:\u2013\u2014-]?\s*(?P<title>.*)$", re.I)
_SMALL_WORDS = {"dan", "atau", "di", "ke", "dari", "yang", "untuk", "dengan", "serta", "atas",
                "oleh", "para", "and", "or", "of", "the", "for", "to", "in", "on", "by", "with"}
# A line that ends like this continues on the next one: "...diatur dalam / Pasal 4".
_RUNS_ON = re.compile(r"(?:\b(?:dalam|pada|di|dengan|dan|atau|sesuai|menurut|dari|oleh|per|"
                      r"in|of|under|and|or|with|by|to)|,)$", re.I)


def _is_title(line: str) -> bool:
    """A short line written as a title: capitals, or Title Case."""
    if not line or len(line) > 70 or not line[0].isupper() or line[-1] in ".;,:":
        return False
    words = [w.strip("()/&,-") for w in line.split()]
    words = [w for w in words if w]
    return len(words) <= 10 and all(
        w[0].isupper() or w[0].isdigit() or w.lower() in _SMALL_WORDS for w in words)


def _article(lines: list[str], i: int) -> tuple[str, int] | None:
    """(section title, lines used) when line `i` opens a numbered article, with
    its title on the same line or the next one. A mention of an article in
    running text ("...dalam / Pasal 4 ayat (2)") is not one."""
    m = _ARTICLE.match(lines[i])
    if m is None or (i and _RUNS_ON.search(lines[i - 1])):
        return None
    number, title = m["number"], m["title"].strip()
    if title:
        return (f"{number} {title}", 1) if _is_title(title) else None
    following = lines[i + 1] if i + 1 < len(lines) else ""
    if following[:1].islower():
        return None
    if _is_title(following) and _ARTICLE.match(following) is None:
        return f"{number} {following}", 2
    return number, 1


def split_sections(text: str) -> list[Section]:
    lines = _drop_page_headers([l for l in text.splitlines() if l.strip()])
    sections: list[tuple[str, list[str]]] = []
    title, body = "", []
    i = 0
    while i < len(lines):
        line = lines[i]
        heading = _article(lines, i) or ((line, 1) if _is_heading(line) else None)
        if heading:
            if body or title:
                sections.append((title, body))
            title, body = heading[0], []
            i += heading[1]
        else:
            body.append(line)
            i += 1
    if body or title:
        sections.append((title, body))
    return [
        Section(ref=f"S{i}", title=t or "Pembuka", text="\n".join(b).strip())
        for i, (t, b) in enumerate(sections, 1)
    ]


_SPREADSHEET = (".xlsx", ".csv")


def _sheet_sections(text: str) -> list[Section]:
    """A spreadsheet has no headings to find: each sheet is one section."""
    if not text.startswith("## "):  # CSV: one unnamed sheet
        out = [("", text)] if text.strip() else []
    else:
        out = [
            tuple(block.partition("\n")[::2])
            for block in text.removeprefix("## ").split("\n\n## ")
        ]
    return [
        Section(ref=f"S{i}", title=t or "Lembar", text=b)
        for i, (t, b) in enumerate(out, 1)
    ]


def extract_sections(filename: str, data: bytes) -> list[Section]:
    text = extract_text(filename, data)
    if filename.lower().endswith(_SPREADSHEET):
        # No OCR noise or page headers to clean in a spreadsheet.
        return _sheet_sections(text)
    return split_sections(normalize(text))
