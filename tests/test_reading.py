from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from reading import NoXmlFound, read_xml, xml_bytes
from rules import Supplier, check_invoice

INVOICES = Path(__file__).parent.parent / "testdata" / "invoices"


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
    # Reading and deciding meet for the first time. The invoice is clean —
    # but it should be GEPRUEFT_MIT_HINWEIS, not GEPRUEFT, because a 2%
    # Skonto is running. read_xml does not see it yet. See below.
    invoice = read_xml(INVOICES / "INV-002_baustoff_nord_zugferd.pdf")
    nord = Supplier("BauStoff Nord GmbH", False, True, True)
    status, findings = check_invoice(invoice, nord, {}, {}, date(2026, 12, 8))
    assert status == "GEPRUEFT"
    assert findings == []