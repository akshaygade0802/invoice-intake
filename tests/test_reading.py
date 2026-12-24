import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from reading import (
    NotEnoughText,
    NoXmlFound,
    Unreadable,
    german_number,
    ocr_text,
    pdf_text,
    read_invoice,
    read_ocr,
    read_pdf,
    read_xml,
    xml_bytes,
)

from rules import Supplier, check_invoice

INVOICES = Path(__file__).parent.parent / "testdata" / "invoices"

EXPECTED = {
    e["id"]: e
    for e in json.loads((INVOICES.parent / "expected.json").read_text())
}

def test_xrechnung_is_read_exactly():
    invoice = read_xml(INVOICES / "INV-006_elektro_vogt_xrechnung.xml")
    assert invoice.supplier_name == "Elektro Vogt GmbH"
    assert invoice.invoice_number == "EV-2026-0774"
    assert invoice.invoice_date == date(2026, 12, 7)
    assert invoice.purchase_order == "PO-2026-0095"
    assert invoice.stated_gross == Decimal("6664.00")
    assert len(invoice.lines) == 3


def test_zugferd_xml_comes_out_of_the_pdf():
    invoice = read_xml(INVOICES / "INV-002_baustoff_nord_zugferd.pdf")
    assert invoice.invoice_number == "2026-11883"
    assert invoice.stated_gross == Decimal("28084.00")
    assert invoice.lines[0].unit == "Sack"


def test_the_lines_add_up_exactly():
    # Nothing was guessed, so this is exact — no tolerance allowed.
    for name in ("INV-006_elektro_vogt_xrechnung.xml", "INV-002_baustoff_nord_zugferd.pdf"):
        invoice = read_xml(INVOICES / name)
        assert sum(line.amount for line in invoice.lines) == invoice.stated_net


def test_a_plain_pdf_carries_no_xml():
    with pytest.raises(NoXmlFound):
        xml_bytes(INVOICES / "INV-001_schulz_geruestbau.pdf")


def test_inv_002_passes_the_checks_but_the_skonto_is_missed():
    # A known gap, not a bug: the Skonto lives in a German sentence in the
    # payment terms, which read_xml cannot parse. The model will fix it.
    # When it does, THIS TEST WILL FAIL — and that is correct. Update it
    # to expect GEPRUEFT_MIT_HINWEIS then. See the xfail in test_pipeline.py.
    invoice = read_xml(INVOICES / "INV-002_baustoff_nord_zugferd.pdf")
    nord = Supplier("BauStoff Nord GmbH", False, True, True)
    status, findings = check_invoice(invoice, nord, {}, {}, date(2026, 12, 8))
    assert status == "GEPRUEFT"
    assert findings == []


def test_german_numbers():
    assert german_number("1.234,56") == Decimal("1234.56")
    assert german_number("456,00") == Decimal("456.00")
    assert german_number("50") == Decimal("50")


@pytest.mark.parametrize("invoice_id,filename", [
    ("INV-001", "INV-001_schulz_geruestbau.pdf"),
    ("INV-004", "INV-004_hotel_adler.pdf"),
    ("INV-005", "INV-005_aral_tankkarte.pdf"),
    ("INV-007", "INV-007_baustoff_nord_duplikat.pdf"),
    ("INV-008", "INV-008_kran_weber.pdf"),
    ("INV-009", "INV-009_trockenbau_keller.pdf"),
    ("INV-010", "INV-010_maler_ritter.pdf"),
    ("INV-012", "INV-012_geruestbau_pfeiffer.pdf"),
])
def test_every_pdf_matches_expected_json(invoice_id, filename):
    invoice = read_pdf(INVOICES / filename)
    want = EXPECTED[invoice_id]["fields"]

    assert invoice.invoice_number == want["invoice_number"]
    assert invoice.invoice_date.isoformat() == want["invoice_date"]
    assert invoice.stated_net == Decimal(want["net"])
    assert invoice.stated_vat == Decimal(want["vat"])
    assert invoice.stated_gross == Decimal(want["gross"])
    assert len(invoice.lines) == want["line_count"]


def test_inv_008_reports_the_wrong_number_the_document_states():
    # The reader's job is to report what is written, not to correct it.
    # check_totals is what notices the lines come to 6968.
    invoice = read_pdf(INVOICES / "INV-008_kran_weber.pdf")
    assert invoice.stated_net == Decimal("6986.00")
    assert sum(line.amount for line in invoice.lines) == Decimal("6968.00")


def test_hotel_adler_adds_two_vat_rates():
    invoice = read_pdf(INVOICES / "INV-004_hotel_adler.pdf")
    assert invoice.stated_vat == Decimal("43.92")        # 24,92 at 7% + 19,00 at 19%
    assert {line.vat_rate for line in invoice.lines} == {Decimal("7"), Decimal("19")}


def test_the_reverse_charge_note_is_found():
    assert read_pdf(INVOICES / "INV-012_geruestbau_pfeiffer.pdf").reverse_charge_note
    assert not read_pdf(INVOICES / "INV-001_schulz_geruestbau.pdf").reverse_charge_note


def test_the_scan_has_no_text_layer():
    with pytest.raises(NotEnoughText):
        pdf_text(INVOICES / "INV-011_container_sauer_scan.pdf")


def test_the_scan_is_read_by_ocr():
    invoice = read_ocr(INVOICES / "INV-011_container_sauer_scan.pdf")
    assert invoice.invoice_number == "CS-2026-9041"
    assert invoice.stated_net == Decimal("830.00")
    assert invoice.stated_gross == Decimal("987.70")
    assert len(invoice.lines) == 3


def test_the_photo_is_unreadable():
    with pytest.raises(Unreadable) as raised:
        ocr_text(INVOICES / "IMG_8841.jpg")
    assert raised.value.confidence < 55.0


def test_read_invoice_picks_the_right_path():
    cases = {
        "INV-006_elektro_vogt_xrechnung.xml": "EV-2026-0774",   # XML
        "INV-002_baustoff_nord_zugferd.pdf": "2026-11883",      # XML inside a PDF
        "INV-001_schulz_geruestbau.pdf": "R-4471",              # pdfplumber
        "INV-011_container_sauer_scan.pdf": "CS-2026-9041",     # OCR
    }
    for filename, number in cases.items():
        assert read_invoice(INVOICES / filename).invoice_number == number


def test_an_unreadable_document_yields_no_invoice_at_all():
    # Not a partial Invoice with empty fields. Nothing. If we could not read
    # it, we must not pretend to have read some of it.
    with pytest.raises(Unreadable):
        read_invoice(INVOICES / "IMG_8841.jpg")