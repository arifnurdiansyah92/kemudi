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


# --- clause numbers -------------------------------------------------------------
# A CR cites the contract's own article, so "Pasal 4" must stay with its text.


def titles(text: str) -> list[str]:
    return [s.title for s in split_sections(normalize(text))]


def test_article_number_stays_with_the_title_on_the_next_line():
    sections = split_sections(normalize(
        "PASAL 3\nJANGKA WAKTU\nPekerjaan selesai dalam 90 hari kalender.\n"
        "PASAL 4\nRUANG LINGKUP PEKERJAAN\n4.2 Penyedia membuat laporan standar.\n"))
    assert [s.title for s in sections] == ["PASAL 3 JANGKA WAKTU", "PASAL 4 RUANG LINGKUP PEKERJAAN"]
    assert "PASAL 4" not in sections[0].text
    assert sections[1].text == "4.2 Penyedia membuat laporan standar."


def test_title_case_articles_are_sections():
    text = ("Pasal 4\nRuang Lingkup\n(1) Penyedia membuat laporan standar.\n"
            "Pasal 5 Biaya dan Pembayaran\nBiaya dibayar dalam tiga termin.\n"
            "BAB II\nKETENTUAN UMUM\nIstilah dalam kontrak ini.\n")
    assert titles(text) == ["Pasal 4 Ruang Lingkup", "Pasal 5 Biaya dan Pembayaran",
                            "BAB II KETENTUAN UMUM"]


def test_article_without_a_title_keeps_its_text():
    sections = split_sections("Pasal 7\n(1) Denda keterlambatan 1 per mil per hari.\nPasal 8\n"
                              "Sengketa diselesaikan secara musyawarah untuk mufakat oleh para pihak.\n")
    assert [s.title for s in sections] == ["Pasal 7", "Pasal 8"]
    assert sections[0].text == "(1) Denda keterlambatan 1 per mil per hari."
    assert sections[1].text.startswith("Sengketa diselesaikan")


def test_a_reference_in_running_text_is_not_a_section():
    text = ("Pasal 9 Ketentuan Lain\nPelaksanaan mengacu pada\n"
            "Pasal 4 ayat (2) dan lampiran lingkup.\n"
            "Hal yang belum diatur dalam\nPasal 5, akan diatur dalam adendum.\n")
    assert titles(text) == ["Pasal 9 Ketentuan Lain"]
