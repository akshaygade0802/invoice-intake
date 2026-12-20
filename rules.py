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


@dataclass(frozen=True)
class Supplier:
    name: str
    bauleistung: bool      # does construction work -> §13b applies
    freistellung: bool     # exemption certificate on file -> no §48 withholding
    po_required: bool = True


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


def check_reverse_charge(supplier, vat_charged, reverse_charge_note) -> list[Finding]:
    findings: list[Finding] = []

    # §13b and §48 apply only to construction work. For every other supplier
    # there is nothing to check here.
    if not supplier.bauleistung:
        return findings

    if vat_charged or not reverse_charge_note:
        findings.append(
            Finding(
                code="reverse_charge_missing",
                message=(
                    "Bauleistung under §13b UStG: the supplier must not charge "
                    "VAT and must state that the recipient owes it."
                ),
            )
        )

    if not supplier.freistellung:
        findings.append(
            Finding(
                code="withholding_tax_due",
                message=(
                    f"No Freistellungsbescheinigung on file for {supplier.name}. "
                    "15% must be withheld under §48 EStG."
                ),
            )
        )

    return findings


def decide(findings) -> str:
    """Turn a list of findings into one status.

    An unreadable document outranks everything: if we could not read it, we
    have no business saying whether it is correct.
    """
    if any(f.code == "document_unreadable" for f in findings):
        return "PRUEFUNG_NOETIG"

    if any(f.hard for f in findings):
        return "FEHLER"

    if findings:
        return "GEPRUEFT_MIT_HINWEIS"

    return "GEPRUEFT"