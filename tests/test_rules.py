from decimal import Decimal

from rules import Line, check_totals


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
