"""The annex of an addendum: what the client asked, which clause it is
outside of, what was agreed and the proof, as a Word file.

Built from an allow-list. Our own discussion never gets in: no comments, no
AI reasoning, no day counts, rates, buffer or margin, no usernames.
"""

import io

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt

from ..store import BaselineVersion, Contract, PodChange, PodLabel
from . import words
from .clock import parse
from .crs import code
from .work import Work, fail

_T = {
    "id": {
        "title": "Lampiran Adendum: Jejak Audit Change Request", "cr": "Change request",
        "addendum": "Nomor adendum", "parties": "Para pihak", "project": "Proyek",
        "contract": "Dokumen kontrak", "baseline": "Versi baseline", "hash": "SHA-256",
        "exported": "Diekspor", "request": "1. Permintaan klien", "by": "Diminta oleh",
        "via": "Lewat", "received": "Diterima", "quote": "Kutipan asli",
        "scope": "2. Kedudukan terhadap kontrak", "clause": "Rujukan pasal",
        "label": "Penetapan", "outside": "Di luar baseline (change request)",
        "reason": "Alasan", "decided": "Ditetapkan oleh",
        "ai": "Penetapan dibantu pemeriksaan AI dan diputuskan oleh orang.",
        "agreed": "3. Yang disepakati", "in": "Termasuk", "out": "Tidak termasuk",
        "schedule": "Dampak jadwal", "price": "Harga", "ppn": "belum termasuk PPN",
        "line": "Komponen", "amount": "Nilai (Rp)", "total": "Jumlah",
        "trail": "4. Surat-menyurat", "date": "Tanggal", "what": "Hal", "who": "Dari klien",
        "answer": "Jawaban", "proof": "5. Bukti", "file": "Berkas", "initials": "Paraf",
        "page": "Halaman", "of": "dari", "spec": "Discovery dan spec",
        "steering": "Pengarahan agent dan perbaikan", "review": "Review dan verifikasi",
        "integration": "Integrasi dan deployment", "uat": "UAT dan BAST",
        "hypercare": "Hypercare", "ai_line": "Biaya AI"},
    "en": {
        "title": "Annex to the Addendum: Change Request Audit Trail", "cr": "Change request",
        "addendum": "Addendum number", "parties": "Parties", "project": "Project",
        "contract": "Contract document", "baseline": "Baseline version", "hash": "SHA-256",
        "exported": "Exported", "request": "1. The client's request", "by": "Requested by",
        "via": "Through", "received": "Received", "quote": "In the client's words",
        "scope": "2. Position under the contract", "clause": "Clause", "label": "Finding",
        "outside": "Outside the baseline (change request)", "reason": "Reason",
        "decided": "Decided by",
        "ai": "The finding was prepared with an AI check and decided by a person.",
        "agreed": "3. What was agreed", "in": "Included", "out": "Not included",
        "schedule": "Effect on the schedule", "price": "Price", "ppn": "excluding VAT",
        "line": "Component", "amount": "Amount (Rp)", "total": "Total",
        "trail": "4. Correspondence", "date": "Date", "what": "Subject", "who": "Client",
        "answer": "Answer", "proof": "5. Evidence", "file": "File", "initials": "Initials",
        "page": "Page", "of": "of", "spec": "Discovery and spec",
        "steering": "Steering the agent and fixes", "review": "Review and verification",
        "integration": "Integration and deployment", "uat": "UAT and BAST",
        "hypercare": "Hypercare", "ai_line": "AI cost"},
}


def missing(w: Work, change: PodChange) -> list[str]:
    """What the annex cannot do without."""
    request, row = w.records.request, _label(w)
    found = []
    if request is None or not request.quote:
        found.append("quote")
    if request is None or not request.evidence:
        found.append("evidence")
    if row is None or not row.clause:
        found.append("clause")
    if row is None or not row.client_reason:
        found.append("client_reason")
    if not change.versions:
        found.append("offer")
    if not w.ctx.client:
        found.append("client_name")
    return found


def _label(w: Work) -> PodLabel | None:
    """The label that made it a CR (signing replaces it with "in baseline")."""
    return (w.db.query(PodLabel).filter_by(story_id=w.card["id"], label="cr_candidate")
            .order_by(PodLabel.id.desc()).first())


def build(w: Work, change: PodChange) -> bytes:
    gaps = missing(w, change)
    if gaps:
        fail("missing", "the annex still misses: " + ", ".join(gaps),
             items=[{"key": k, "why": "missing"} for k in gaps])
    from . import changes

    ctx, lang = w.ctx, w.lang
    t, cal = _T.get(lang, _T["id"]), ctx.rules.calendar
    request, row, version = w.records.request, _label(w), change.versions[-1]

    def day(at):
        return words.day(lang, cal.local(parse(at)))

    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin = section.right_margin = Cm(2.2)
    doc.styles["Normal"].font.name, doc.styles["Normal"].font.size = "Calibri", Pt(10.5)
    _page_numbers(section, t)
    doc.add_heading(t["title"], level=1)

    contract = w.db.query(Contract).filter_by(project_slug=ctx.slug).one_or_none()
    baseline = None
    if contract is not None:
        baseline = (w.db.query(BaselineVersion)
                    .filter_by(contract_id=contract.id, status="approved")
                    .order_by(BaselineVersion.number.desc()).first())
    _pairs(doc, [
        (t["cr"], f"{code(change)}: {change.title}"),
        (t["addendum"], (change.addendum or {}).get("number") or "…"),
        (t["parties"], f"{ctx.terms.get('our_name') or '…'} · {ctx.client}"),
        (t["project"], ctx.name),
        (t["contract"], contract.filename if contract else "…"),
        (t["hash"], (contract.sha256 if contract else "") or "…"),
        (t["baseline"], str(baseline.number) if baseline else "…"),
        (t["exported"], f"{words.day(lang, cal.local(ctx.now))}, {w.who}")])

    doc.add_heading(t["request"], level=2)
    _pairs(doc, [
        (t["by"], ", ".join(x for x in (request.requested_by, request.position) if x)),
        (t["via"], request.source), (t["received"], words.day(lang, _date(request.received_on))),
        (t["quote"], request.quote)])

    doc.add_heading(t["scope"], level=2)
    role = {"delivery_manager": "Delivery Manager", "pd_business": "Product Developer (Business)"}
    _pairs(doc, [
        (t["clause"], row.clause), (t["label"], t["outside"]), (t["reason"], row.client_reason),
        (t["decided"], f"{row.by}, {role.get(row.role, row.role)}, {day(row.at)}")])
    if row.check_id:
        doc.add_paragraph(t["ai"])

    doc.add_heading(t["agreed"], level=2)
    _pairs(doc, [(t["in"], version["scope_in"]), (t["out"], version["scope_out"] or "-"),
                 (t["schedule"], version["schedule_effect"])])
    lines = [(t["ai_line"] if x["key"] == "ai" else t[x["key"]], words.rupiah(x["amount_idr"]))
             for x in changes.client_lines(version["estimate"])]
    lines.append((f"{t['total']} ({t['ppn']})", words.rupiah(version["totals"]["total_idr"])))
    _table(doc, [t["line"], t["amount"]], lines, right={1}, bold_last=True)

    doc.add_heading(t["trail"], level=2)
    trail = []
    for a in w.records.asks:
        if a.kind not in ("clarification", "cr_offer", "cr_interim", "addendum"):
            continue
        answer = words.name(lang, a.answer) if a.answer else "…"
        when = f" ({day(a.answered_at)})" if a.answered_at else ""
        trail.append((day(a.asked_at), words.name(lang, f"ask_{a.kind}"), a.signer or a.recipient,
                      answer + when))
    _table(doc, [t["date"], t["what"], t["who"], t["answer"]], trail)

    doc.add_heading(t["proof"], level=2)
    files = [*(request.evidence or [])]
    for a in w.records.asks:
        files += a.evidence or []
    _table(doc, [t["file"], t["hash"], t["initials"]],
           [(f.get("url") or f["name"], f.get("sha256") or "-", "") for f in files], small={1})

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _date(iso: str):
    from datetime import date

    return date.fromisoformat(iso)


def _pairs(doc, rows) -> None:
    table = doc.add_table(rows=0, cols=2)
    table.style = "Light Grid"
    for key, value in rows:
        cells = table.add_row().cells
        cells[0].width, cells[1].width = Cm(4.2), Cm(12.4)
        cells[0].paragraphs[0].add_run(key).bold = True
        cells[1].text = str(value or "-")
        for run in cells[1].paragraphs[0].runs:
            run.bold = False
    doc.add_paragraph()


def _table(doc, head, rows, right=frozenset(), small=frozenset(), bold_last=False) -> None:
    table = doc.add_table(rows=1, cols=len(head))
    table.style = "Light Grid"
    for i, text in enumerate(head):
        table.rows[0].cells[i].text = text
    for n, row in enumerate(rows):
        cells = table.add_row().cells
        for i, text in enumerate(row):
            p = cells[i].paragraphs[0]
            run = p.add_run(str(text or ""))
            run.bold = bold_last and n == len(rows) - 1
            if i in small:
                run.font.size = Pt(7.5)
            if i in right:
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    doc.add_paragraph()


def _page_numbers(section, t) -> None:
    """"Halaman x dari y" in the footer, as fields Word fills in."""
    p = section.footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    def field(code_text):
        run = p.add_run()
        for kind, text in (("begin", None), (None, code_text), ("end", None)):
            if kind:
                el = OxmlElement("w:fldChar")
                el.set(qn("w:fldCharType"), kind)
            else:
                el = OxmlElement("w:instrText")
                el.set(qn("xml:space"), "preserve")
                el.text = text
            run._r.append(el)

    p.add_run(f"{t['page']} ")
    field("PAGE")
    p.add_run(f" {t['of']} ")
    field("NUMPAGES")
