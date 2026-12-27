"""Rules that decide whether an invoice is acceptable.

No file reading here. No model. Numbers in, findings out.
"""

from dataclasses import dataclass
from decimal import Decimal
from datetime import date, timedelta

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
    stated_amount: Decimal = None

    @property
    def amount(self) -> Decimal:
        """What this line costs.

        Prefer the figure the invoice states. Quantity times unit price is
        only a fallback: a displayed unit price is often rounded, so
        recomputing introduces an error the document never had.
        """
        if self.stated_amount is not None:
            return self.stated_amount
        return (self.quantity * self.unit_price).quantize(Decimal("0.01"))


@dataclass(frozen=True)
class Supplier:
    name: str
    bauleistung: bool      # does construction work -> §13b applies
    freistellung: bool     # exemption certificate on file -> no §48 withholding
    po_required: bool = True
    allowed_vat_rates: frozenset = frozenset({Decimal("19")})


@dataclass(frozen=True)
class Invoice:
    supplier_name: str
    invoice_number: str
    invoice_date: date
    purchase_order: str | None
    lines: list
    stated_net: Decimal
    stated_vat: Decimal
    stated_gross: Decimal
    reverse_charge_note: bool
    payment_terms: str = ""
    skonto_days: int = 0
    skonto_percent: Decimal = Decimal("0")
    skonto_source: str = ""      # model, cache, or empty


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


def check_quantity(lines, ordered, delivered=None, already_invoiced=None) -> list[Finding]:
    """Three-way match, across every invoice against the same order.

    `already_invoiced` maps a description to the quantity billed on earlier
    invoices for this purchase order. Without it, a supplier can bill 320 in
    three instalments of 300, 20 and 20 and every one passes on its own.
    """
    findings: list[Finding] = []
    delivered = delivered or {}
    already_invoiced = already_invoiced or {}

    for item in lines:
        name = item.description
        before = already_invoiced.get(name, Decimal("0"))
        total = before + item.quantity

        if name in ordered and total > ordered[name]:
            findings.append(
                Finding(
                    code="quantity_over_order",
                    message=(
                        f"{name}: {item.quantity} {item.unit} billed now, "
                        f"{before} {item.unit} already billed against this order, "
                        f"{ordered[name]} {item.unit} ordered."
                    ),
                )
            )
            continue

        if name in delivered and total > delivered[name]:
            findings.append(
                Finding(
                    code="quantity_over_order",
                    message=(
                        f"{name}: {total} {item.unit} billed in total, "
                        f"only {delivered[name]} {item.unit} delivered."
                    ),
                )
            )

    return findings


def check_price(lines, agreed) -> list[Finding]:
    """Compare the billed unit price against the price on the order.

    `agreed` maps a line description to the agreed unit price.
    Charging less than agreed is fine. Charging more is not.
    """
    findings: list[Finding] = []

    for item in lines:
        if item.description not in agreed:
            continue

        price = agreed[item.description]
        if item.unit_price - price <= TOLERANCE:
            continue

        extra = ((item.unit_price - price) * item.quantity).quantize(Decimal("0.01"))
        findings.append(
            Finding(
                code="price_over_order",
                message=(
                    f"{item.description}: {item.unit_price} per {item.unit} billed, "
                    f"{price} agreed. That is {extra} more than the order."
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

    The discount is taken from the gross amount, which is the normal German
    convention. See the README: a clause on the net amount exists and is not
    handled here.
    """
    if not skonto_days or not skonto_percent:
        return []

    deadline = invoice_date + timedelta(days=skonto_days)

    if today > deadline:
        return []

    saving = (gross * skonto_percent / Decimal("100")).quantize(Decimal("0.01"))
    payable = (gross - saving).quantize(Decimal("0.01"))

    return [
        Finding(
            code="skonto_deadline",
            hard=False,
            message=(
                f"{skonto_percent}% Skonto until {deadline.isoformat()}: pay "
                f"{payable} instead of {gross}, saving {saving}. The VAT share "
                f"is corrected under §17 UStG when the payment is booked."
            ),
        )
    ]


def check_invoice(invoice, supplier, ordered, seen, today,
                  delivered=None, already_invoiced=None, agreed_prices=None):
    """Run every check and return (status, findings)."""
    findings: list[Finding] = []

    findings += check_totals(
        invoice.lines, invoice.stated_net, invoice.stated_vat, invoice.stated_gross
    )

    # §13b governs VAT entirely for construction suppliers, and
    # check_reverse_charge already covers it. Running the rate check as well
    # would report one fault twice and make the reviewer check it twice.
    if not supplier.bauleistung:
        findings += check_vat_rate(supplier, invoice.lines)

    findings += check_reverse_charge(
        supplier,
        vat_charged=invoice.stated_vat > 0,
        reverse_charge_note=invoice.reverse_charge_note,
    )
    findings += check_quantity(invoice.lines, ordered, delivered, already_invoiced)
    findings += check_price(invoice.lines, agreed_prices or {})
    findings += check_purchase_order(supplier, invoice.purchase_order)
    findings += check_duplicate(
        invoice.supplier_name, invoice.invoice_number, invoice.stated_gross, seen
    )
    findings += check_skonto(
        invoice.invoice_date,
        invoice.skonto_days,
        invoice.skonto_percent,
        invoice.stated_gross,
        today,
    )

    return decide(findings), findings