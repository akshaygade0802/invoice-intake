"""Rules that decide whether an invoice is acceptable.

No file reading here. No model. Numbers in, findings out.
"""

from dataclasses import dataclass
from decimal import Decimal

# Per-line rounding and per-total rounding can legitimately differ by a cent
# or two. A transposition error (6.986 vs 6.968) is 18 euros out, so a small
# tolerance costs nothing and stops false alarms.
TOLERANCE = Decimal("0.02")


@dataclass(frozen=True)
class Finding:
    code: str
    message: str
    hard: bool = True


@dataclass(frozen=True)
class Line:
    description: str
    quantity: Decimal
    unit: str
    unit_price: Decimal
    vat_rate: Decimal

    @property
    def amount(self) -> Decimal:
        return (self.quantity * self.unit_price).quantize(Decimal("0.01"))


def check_totals(lines, stated_net, stated_vat, stated_gross) -> list[Finding]:
    findings: list[Finding] = []

    computed_net = sum((item.amount for item in lines), Decimal("0.00"))

    if abs(computed_net - stated_net) > TOLERANCE:
        findings.append(
            Finding(
                code="totals_mismatch",
                message=(
                    f"Line items add up to {computed_net}, "
                    f"but the invoice states a net of {stated_net}."
                ),
            )
        )

    if abs((stated_net + stated_vat) - stated_gross) > TOLERANCE:
        findings.append(
            Finding(
                code="totals_mismatch",
                message=(
                    f"Net {stated_net} plus VAT {stated_vat} is "
                    f"{stated_net + stated_vat}, but the invoice states a "
                    f"gross of {stated_gross}."
                ),
            )
        )

    return findings
