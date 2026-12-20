"""Rules that decide whether an invoice is acceptable.

No file reading here. No model. Numbers in, findings out.
"""

from dataclasses import dataclass
from decimal import Decimal
from datetime import timedelta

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
    allowed_vat_rates: frozenset = frozenset({Decimal("19")})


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


def check_quantity(lines, ordered) -> list[Finding]:
    """Compare billed quantities against the purchase order.

    `ordered` maps a line description to the quantity on the order.
    Billing less than ordered is fine — part deliveries are normal.
    Billing more is not.
    """
    findings: list[Finding] = []

    for item in lines:
        if item.description not in ordered:
            # Matching by exact description is brittle. A line we cannot match
            # is left alone rather than guessed at. See the note below.
            continue

        if item.quantity > ordered[item.description]:
            findings.append(
                Finding(
                    code="quantity_over_order",
                    message=(
                        f"{item.description}: {item.quantity} {item.unit} billed, "
                        f"{ordered[item.description]} {item.unit} ordered."
                    ),
                )
            )

    return findings


def check_purchase_order(supplier, purchase_order) -> list[Finding]:
    if supplier.po_required and not purchase_order:
        return [
            Finding(
                code="no_purchase_order",
                message=(
                    f"{supplier.name} requires a purchase order and the invoice "
                    "names none."
                ),
            )
        ]

    return []


def check_duplicate(supplier_name, invoice_number, gross, seen) -> list[Finding]:
    """`seen` maps (supplier, invoice number) to the gross already recorded.

    An invoice number is unique per supplier, so a repeat is always worth
    stopping — even when the amount has changed, which is the more interesting
    case of the two.
    """
    key = (supplier_name, invoice_number)

    if key not in seen:
        return []

    previous = seen[key]

    if previous == gross:
        message = (
            f"Invoice {invoice_number} from {supplier_name} for {gross} "
            "has already been recorded."
        )
    else:
        message = (
            f"Invoice {invoice_number} from {supplier_name} was already "
            f"recorded for {previous}; this one states {gross}."
        )

    return [Finding(code="duplicate_invoice", message=message)]


def check_vat_rate(supplier, lines) -> list[Finding]:
    findings: list[Finding] = []

    for item in lines:
        if item.vat_rate not in supplier.allowed_vat_rates:
            allowed = ", ".join(f"{r}%" for r in sorted(supplier.allowed_vat_rates))
            findings.append(
                Finding(
                    code="vat_rate_wrong",
                    message=(
                        f"{item.description}: {item.vat_rate}% charged. "
                        f"{supplier.name} may charge {allowed}."
                    ),
                )
            )

    return findings


def check_skonto(invoice_date, skonto_days, skonto_percent, gross, today) -> list[Finding]:
    """Flag an early-payment discount that is still worth taking.

    `today` is passed in rather than read from the clock, so this can be
    tested. A function that asks the system what day it is cannot be.
    """
    if not skonto_days or not skonto_percent:
        return []

    deadline = invoice_date + timedelta(days=skonto_days)

    if today > deadline:
        return []

    saving = (gross * skonto_percent / Decimal("100")).quantize(Decimal("0.01"))

    return [
        Finding(
            code="skonto_deadline",
            hard=False,
            message=(
                f"{skonto_percent}% Skonto until {deadline.isoformat()} "
                f"saves {saving} if paid by then."
            ),
        )
    ]