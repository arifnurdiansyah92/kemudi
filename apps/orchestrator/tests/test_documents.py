from pathlib import Path

import io

import pytest
from openpyxl import Workbook

from kemudi_ai.documents import extract_sections, extract_text, normalize, split_sections

FIXTURE = (Path(__file__).parent / "fixtures" / "contract_text.txt").read_text(
    encoding="utf-8"
)


def test_normalize_fixes_ocr():
    assert normalize("lntegrasi Payment") == "Integrasi Payment"
    assert normalize("Tennin 2") == "Termin 2"
    assert normalize("Gateway (VA/ORIS)") == "Gateway (VA/QRIS)"
    assert normalize("Rp 30 .000.000") == "Rp 30.000.000"


def test_split_finds_scope_and_terms():
    sections = split_sections(normalize(FIXTURE))
    titles = [s.title for s in sections]
    assert "RUANG LINGKUP PEKERJAAN" in titles
    terms = next(s for s in sections if s.title == "KETENTUAN TAMBAHAN")
    assert "Change Request" in terms.text
    assert [s.ref for s in sections] == [f"S{i}" for i in range(1, len(sections) + 1)]


def test_page_headers_dropped():
    text = normalize(FIXTURE)
    assert all("Vendor Contoh" not in s.text.splitlines()[0:1][0]
               for s in split_sections(text) if s.text)


def test_rejects_unknown_type():
    with pytest.raises(ValueError):
        extract_text("contract.pptx", b"")


def _xlsx(sheets: dict[str, list[list]]) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_xlsx_rows_carry_their_headers():
    data = _xlsx({
        "Kebutuhan": [
            ["Fitur", "Prioritas", "Catatan"],
            ["Login SSO", "Tinggi", None],
            [None, None, None],
            ["Export laporan", 2.0, "per bulan"],
        ],
        "Kosong": [],
    })
    text = extract_text("Kebutuhan.XLSX", data)
    assert text == (
        "## Kebutuhan\n"
        "- Fitur: Login SSO; Prioritas: Tinggi\n"
        "- Fitur: Export laporan; Prioritas: 2; Catatan: per bulan"
    )


def test_xlsx_caps_long_sheets():
    rows = [["Fitur"]] + [[f"F{i}"] for i in range(510)]
    text = extract_text("big.xlsx", _xlsx({"S": rows}))
    assert "F499" in text and "F500" not in text
    assert text.endswith("(+10 more rows not shown)")


def test_xlsx_broken_file_is_a_value_error():
    with pytest.raises(ValueError):
        extract_text("broken.xlsx", b"not a zip")


def test_csv_with_bom():
    data = "\ufeffFitur,Prioritas\nLogin,Tinggi\n".encode("utf-8")
    assert extract_text("a.csv", data) == "- Fitur: Login; Prioritas: Tinggi"


def test_xlsx_sections_are_sheets():
    data = _xlsx({
        "Ruang Lingkup": [["Modul", "Hari"], ["Login", 3], ["Laporan", 5]],
        "Termin": [["Termin", "Nilai"], ["1", "Rp 30.000.000"]],
    })
    sections = extract_sections("sow.xlsx", data)
    assert [(s.ref, s.title) for s in sections] == [("S1", "Ruang Lingkup"), ("S2", "Termin")]
    assert sections[0].text == "- Modul: Login; Hari: 3\n- Modul: Laporan; Hari: 5"


def test_csv_is_one_section():
    sections = extract_sections("sow.csv", b"Modul,Hari\nLogin,3\n")
    assert len(sections) == 1 and sections[0].text == "- Modul: Login; Hari: 3"
