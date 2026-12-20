from decimal import Decimal
from rules import Line, Supplier, check_reverse_charge, check_totals


def supplier(bau, frei):
    return Supplier(name="x", bauleistung=bau, freistellung=frei)


def test_schulz_charges_vat_on_a_bauleistung():
    # INV-001: VAT charged where §13b applies, and no exemption certificate
    findings = check_reverse_charge(supplier(True, False), vat_charged=True, reverse_charge_note=False)
    assert [f.code for f in findings] == ["reverse_charge_missing", "withholding_tax_due"]


def test_pfeiffer_does_it_correctly():
    # INV-012: no VAT, note present, certificate on file
    findings = check_reverse_charge(supplier(True, True), vat_charged=False, reverse_charge_note=True)
    assert findings == []


def test_bauleistung_without_the_note_is_still_wrong():
    # no VAT charged, but the invoice never says why
    findings = check_reverse_charge(supplier(True, True), vat_charged=False, reverse_charge_note=False)
    assert [f.code for f in findings] == ["reverse_charge_missing"]


def test_ordinary_supplier_charging_vat_is_fine():
    # not construction work, so §13b and §48 do not apply at all
    findings = check_reverse_charge(supplier(False, False), vat_charged=True, reverse_charge_note=False)
    assert findings == []


def line(qty, price, rate=19):
    return Line(
        description="x",
        quantity=Decimal(qty),
        unit="Stk",
        unit_price=Decimal(price),
        vat_rate=Decimal(rate),
    )


def test_clean_invoice_has_no_findings():
    lines = [line("2", "100.00")]
    assert check_totals(lines, Decimal("200.00"), Decimal("38.00"), Decimal("238.00")) == []


def test_inv_008_net_does_not_match_lines():
    lines = [line("3", "1450.00"), line("1", "890.00"), line("24", "72.00")]
    findings = check_totals(lines, Decimal("6986.00"), Decimal("1323.92"), Decimal("8309.92"))
    assert [f.code for f in findings] == ["totals_mismatch"]


def test_gross_does_not_match_net_plus_vat():
    lines = [line("2", "100.00")]
    findings = check_totals(lines, Decimal("200.00"), Decimal("38.00"), Decimal("240.00"))
    assert [f.code for f in findings] == ["totals_mismatch"]


def test_one_cent_rounding_is_tolerated():
    lines = [line("3", "33.33")]
    assert check_totals(lines, Decimal("100.00"), Decimal("19.00"), Decimal("119.00")) == []
