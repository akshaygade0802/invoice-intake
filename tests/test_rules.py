from decimal import Decimal
from rules import Finding, Line, Supplier, check_reverse_charge, check_totals, decide, check_purchase_order, check_quantity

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


def finding(code, hard=True):
    return Finding(code=code, message="x", hard=hard)


def test_nothing_wrong_is_gepruft():
    assert decide([]) == "GEPRUEFT"


def test_only_a_soft_finding_is_a_hint():
    assert decide([finding("skonto_deadline", hard=False)]) == "GEPRUEFT_MIT_HINWEIS"


def test_a_hard_finding_is_an_error():
    assert decide([finding("totals_mismatch")]) == "FEHLER"


def test_a_hard_finding_outranks_a_soft_one():
    findings = [finding("skonto_deadline", hard=False), finding("totals_mismatch")]
    assert decide(findings) == "FEHLER"


def test_unreadable_outranks_everything():
    # if we could not read it, we cannot claim the numbers are wrong either
    findings = [finding("document_unreadable"), finding("totals_mismatch")]
    assert decide(findings) == "PRUEFUNG_NOETIG"


def test_inv_009_bills_more_than_was_ordered():
    # 380 m² billed against 320 ordered
    lines = [Line("Trockenbau", Decimal("380"), "m²", Decimal("48.50"), Decimal("0"))]
    findings = check_quantity(lines, {"Trockenbau": Decimal("320")})
    assert [f.code for f in findings] == ["quantity_over_order"]


def test_billing_exactly_what_was_ordered_is_fine():
    lines = [Line("Trockenbau", Decimal("320"), "m²", Decimal("48.50"), Decimal("0"))]
    assert check_quantity(lines, {"Trockenbau": Decimal("320")}) == []


def test_part_delivery_is_fine():
    lines = [Line("Trockenbau", Decimal("200"), "m²", Decimal("48.50"), Decimal("0"))]
    assert check_quantity(lines, {"Trockenbau": Decimal("320")}) == []


def test_an_unmatched_line_is_left_alone():
    # deliberate: we would rather miss it than invent an order line
    lines = [Line("Etwas anderes", Decimal("5"), "Stk", Decimal("10.00"), Decimal("19"))]
    assert check_quantity(lines, {"Trockenbau": Decimal("320")}) == []


def test_missing_purchase_order_when_one_is_required():
    findings = check_purchase_order(Supplier("x", False, True, po_required=True), None)
    assert [f.code for f in findings] == ["no_purchase_order"]


def test_purchase_order_present():
    assert check_purchase_order(Supplier("x", False, True, po_required=True), "PO-2026-0088") == []


def test_aral_needs_no_purchase_order():
    # INV-005: fuel card, no order exists and none is expected
    assert check_purchase_order(Supplier("Aral", False, True, po_required=False), None) == []