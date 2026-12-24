from datetime import date
from decimal import Decimal

from rules import (
    Finding,
    Invoice,
    Line,
    Supplier,
    check_duplicate,
    check_invoice,
    check_price,
    check_purchase_order,
    check_quantity,
    check_reverse_charge,
    check_skonto,
    check_totals,
    check_vat_rate,
    decide,
)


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


def test_inv_007_is_a_duplicate_of_inv_002():
    seen = {("BauStoff Nord GmbH", "2026-11883"): Decimal("28084.00")}
    findings = check_duplicate("BauStoff Nord GmbH", "2026-11883", Decimal("28084.00"), seen)
    assert [f.code for f in findings] == ["duplicate_invoice"]


def test_a_new_invoice_number_is_fine():
    seen = {("BauStoff Nord GmbH", "2026-11883"): Decimal("28084.00")}
    assert check_duplicate("BauStoff Nord GmbH", "2026-11999", Decimal("500.00"), seen) == []


def test_same_number_from_a_different_supplier_is_fine():
    # invoice numbers are unique per supplier, not across all of them
    seen = {("BauStoff Nord GmbH", "2026-11883"): Decimal("28084.00")}
    assert check_duplicate("Kran Weber GmbH", "2026-11883", Decimal("900.00"), seen) == []


def test_same_number_with_a_changed_amount_is_reported():
    seen = {("BauStoff Nord GmbH", "2026-11883"): Decimal("28084.00")}
    findings = check_duplicate("BauStoff Nord GmbH", "2026-11883", Decimal("31000.00"), seen)
    assert [f.code for f in findings] == ["duplicate_invoice"]
    assert "28084.00" in findings[0].message


def test_inv_010_charges_seven_percent_on_goods():
    ritter = Supplier("Malerbetrieb Ritter", False, True)
    lines = [Line("Dispersionsfarbe", Decimal("180"), "Eimer", Decimal("34.50"), Decimal("7"))]
    assert [f.code for f in check_vat_rate(ritter, lines)] == ["vat_rate_wrong"]


def test_inv_004_mixes_two_rates_legitimately():
    adler = Supplier("Hotel Adler", False, True,
                     allowed_vat_rates=frozenset({Decimal("7"), Decimal("19")}))
    lines = [
        Line("Übernachtung", Decimal("8"), "Nacht", Decimal("44.50"), Decimal("7")),
        Line("Parkplatz", Decimal("4"), "Tag", Decimal("25.00"), Decimal("19")),
    ]
    assert check_vat_rate(adler, lines) == []


def test_reverse_charge_supplier_charges_nothing():
    pfeiffer = Supplier("Gerüstbau Pfeiffer", True, True,
                        allowed_vat_rates=frozenset({Decimal("0")}))
    lines = [Line("Gerüst", Decimal("150"), "m²", Decimal("43.40"), Decimal("0"))]
    assert check_vat_rate(pfeiffer, lines) == []


def test_inv_002_skonto_is_still_available():
    # BauStoff Nord, invoiced 05.12., 2% within 10 days, gross 28.084,00
    findings = check_skonto(date(2026, 12, 5), 10, Decimal("2"), Decimal("28084.00"), date(2026, 12, 8))
    assert [f.code for f in findings] == ["skonto_deadline"]
    assert findings[0].hard is False
    assert "561.68" in findings[0].message


def test_skonto_on_the_last_day_still_counts():
    # deadline is 15.12. — paying on the deadline still earns the discount
    findings = check_skonto(date(2026, 12, 5), 10, Decimal("2"), Decimal("28084.00"), date(2026, 12, 15))
    assert [f.code for f in findings] == ["skonto_deadline"]


def test_skonto_deadline_already_passed():
    findings = check_skonto(date(2026, 12, 5), 10, Decimal("2"), Decimal("28084.00"), date(2026, 12, 16))
    assert findings == []


def test_no_skonto_terms_at_all():
    assert check_skonto(date(2026, 12, 5), 0, Decimal("0"), Decimal("500.00"), date(2026, 12, 6)) == []


def test_a_skonto_hint_is_not_an_error():
    findings = check_skonto(date(2026, 12, 5), 10, Decimal("2"), Decimal("28084.00"), date(2026, 12, 8))
    assert decide(findings) == "GEPRUEFT_MIT_HINWEIS"


def test_inv_001_end_to_end():
    schulz = Supplier("Schulz Gerüstbau GmbH", True, False, True, frozenset({Decimal("0")}))
    invoice = Invoice(
        "Schulz Gerüstbau GmbH", "R-4471", date(2026, 12, 4), "PO-2026-0088",
        [
            Line("Gerüst Stellung", Decimal("50"), "m²", Decimal("42.00"), Decimal("19")),
            Line("Gerüst Vorhaltung", Decimal("4"), "Wo", Decimal("500.00"), Decimal("19")),
            Line("Abbau", Decimal("1"), "psch", Decimal("3900.00"), Decimal("19")),
        ],
        Decimal("8000.00"), Decimal("1520.00"), Decimal("9520.00"), reverse_charge_note=False,
    )
    status, findings = check_invoice(invoice, schulz, {}, {}, date(2026, 12, 20))
    assert status == "FEHLER"
    assert [f.code for f in findings] == ["reverse_charge_missing", "withholding_tax_due"]


def baustoff_invoice():
    return Invoice(
        "BauStoff Nord GmbH", "2026-11883", date(2026, 12, 5), "PO-2026-0091",
        [
            Line("Zement CEM II 42,5", Decimal("240"), "Sack", Decimal("18.50"), Decimal("19")),
            Line("Kantholz 10x10", Decimal("600"), "m", Decimal("14.20"), Decimal("19")),
            Line("Dämmplatten WLG 035", Decimal("400"), "m²", Decimal("26.60"), Decimal("19")),
        ],
        Decimal("23600.00"), Decimal("4484.00"), Decimal("28084.00"),
        reverse_charge_note=False, skonto_days=10, skonto_percent=Decimal("2"),
    )


def test_inv_002_is_clean_with_a_skonto_hint():
    nord = Supplier("BauStoff Nord GmbH", False, True, True)
    status, findings = check_invoice(baustoff_invoice(), nord, {}, {}, date(2026, 12, 8))
    assert status == "GEPRUEFT_MIT_HINWEIS"
    assert [f.code for f in findings] == ["skonto_deadline"]


def test_inv_007_is_the_same_invoice_sent_twice():
    nord = Supplier("BauStoff Nord GmbH", False, True, True)
    seen = {("BauStoff Nord GmbH", "2026-11883"): Decimal("28084.00")}
    status, findings = check_invoice(baustoff_invoice(), nord, {}, seen, date(2026, 12, 20))
    assert status == "FEHLER"
    assert [f.code for f in findings] == ["duplicate_invoice"]


def test_a_bauleistung_supplier_is_not_reported_twice():
    # Schulz charges 19% where §13b applies. That is one fault, not two:
    # the rate check must stay quiet and let §13b speak.
    schulz = Supplier("Schulz", True, True, True, frozenset({Decimal("0")}))
    invoice = Invoice(
        "Schulz", "R-1", date(2026, 12, 4), "PO-1",
        [Line("Gerüst", Decimal("10"), "m²", Decimal("100.00"), Decimal("19"))],
        Decimal("1000.00"), Decimal("190.00"), Decimal("1190.00"), reverse_charge_note=False,
    )
    _, findings = check_invoice(invoice, schulz, {}, {}, date(2026, 12, 20))
    assert [f.code for f in findings] == ["reverse_charge_missing"]


def test_billed_more_than_was_delivered():
    # ordered 320, delivered 300, billed 320 — matches the order, but 20 never arrived
    lines = [Line("Trockenbau", Decimal("320"), "m²", Decimal("48.50"), Decimal("0"))]
    findings = check_quantity(lines, {"Trockenbau": Decimal("320")}, {"Trockenbau": Decimal("300")})
    assert [f.code for f in findings] == ["quantity_over_order"]
    assert "delivered" in findings[0].message


def test_over_order_is_reported_once_not_twice():
    # 380 billed against 320 ordered and 320 delivered: one fault, one finding
    lines = [Line("Trockenbau", Decimal("380"), "m²", Decimal("48.50"), Decimal("0"))]
    findings = check_quantity(lines, {"Trockenbau": Decimal("320")}, {"Trockenbau": Decimal("320")})
    assert len(findings) == 1


def test_a_part_delivery_is_fine():
    lines = [Line("Farbe", Decimal("300"), "Eimer", Decimal("34.50"), Decimal("19"))]
    assert check_quantity(lines, {"Farbe": Decimal("320")}, {"Farbe": Decimal("300")}) == []


def test_instalments_cannot_add_up_past_the_order():
    # 300 and 20 already billed; this third invoice for 20 takes the order to 340
    lines = [Line("Farbe", Decimal("20"), "Eimer", Decimal("34.50"), Decimal("19"))]
    findings = check_quantity(
        lines,
        {"Farbe": Decimal("320")},
        {"Farbe": Decimal("340")},
        already_invoiced={"Farbe": Decimal("320")},
    )
    assert [f.code for f in findings] == ["quantity_over_order"]


def test_billing_above_the_agreed_price():
    lines = [Line("Fassadengerüst", Decimal("420"), "m²", Decimal("14.00"), Decimal("0"))]
    findings = check_price(lines, {"Fassadengerüst": Decimal("11.50")})
    assert [f.code for f in findings] == ["price_over_order"]
    assert "1050.00" in findings[0].message


def test_the_agreed_price_passes():
    lines = [Line("Fassadengerüst", Decimal("420"), "m²", Decimal("11.50"), Decimal("0"))]
    assert check_price(lines, {"Fassadengerüst": Decimal("11.50")}) == []


def test_a_discount_is_not_a_problem():
    lines = [Line("Fassadengerüst", Decimal("420"), "m²", Decimal("10.00"), Decimal("0"))]
    assert check_price(lines, {"Fassadengerüst": Decimal("11.50")}) == []


def test_a_line_not_on_the_order_is_left_alone():
    lines = [Line("Etwas anderes", Decimal("5"), "Stk", Decimal("99.00"), Decimal("19"))]
    assert check_price(lines, {"Fassadengerüst": Decimal("11.50")}) == []