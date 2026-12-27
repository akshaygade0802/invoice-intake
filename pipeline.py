"""Run one invoice, or a whole folder, from file to verdict.

This is the only place that knows about both halves: it reads a document,
looks up what the company already knows about that supplier and that order,
and hands both to the rules.
"""

import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from reading import Unreadable, read_invoice
from rules import Finding, Supplier, check_invoice, decide

MASTER = Path(__file__).parent / "testdata" / "master"


def load_master(folder=MASTER):
    suppliers = {
        name: Supplier(
            name=name,
            bauleistung=info["bauleistung"],
            freistellung=info["freistellung"],
            po_required=info["po_required"],
            allowed_vat_rates=frozenset(
                Decimal(r) for r in info.get("allowed_vat_rates", ["19"])
            ),
        )
        for name, info in json.loads((folder / "suppliers.json").read_text()).items()
    }
    orders = json.loads((folder / "purchase_orders.json").read_text())
    notes = json.loads((folder / "delivery_notes.json").read_text())
    return suppliers, orders, notes


def load_raw_suppliers(folder=MASTER):
    """Supplier master data as it sits on disk, for the DATEV export.

    The rules only need a few fields, so load_master narrows it down. The
    export needs the accounting fields too, so it reads the file as it is.
    """
    return json.loads((folder / "suppliers.json").read_text())


def load_datev_config(folder=MASTER):
    return json.loads((folder / "datev.json").read_text())


def skonto_amount(invoice, findings):
    """The discount in euros, if one was found. Goes in the DATEV Skonto column."""
    if not any(f.code == "skonto_deadline" for f in findings):
        return None
    return (invoice.stated_gross * invoice.skonto_percent / Decimal("100")).quantize(
        Decimal("0.01")
    )


def order_quantities(order):
    return {d: Decimal(str(q)) for d, q, u, p in order["lines"]}


def order_prices(order):
    return {d: Decimal(p) for d, q, u, p in order["lines"]}


def process(path, suppliers, orders, notes, today, seen=None,
            already_invoiced=None, read_terms=None):
    """Read one document and judge it. Returns (status, findings, invoice)."""
    seen = seen if seen is not None else {}

    try:
        invoice = read_invoice(path)
    except Unreadable as problem:
        finding = Finding(
            code="document_unreadable",
            message=(
                f"{problem.filename}: OCR confidence {problem.confidence:.0f}%, "
                f"{problem.characters} characters. Ask the supplier to send it again."
            ),
        )
        return decide([finding]), [finding], None

    # The one place a model is used: payment terms are free text, so nothing
    # else can read them. Python still does every calculation that follows.
    if read_terms is not None and invoice.payment_terms:
        reading = read_terms(invoice.payment_terms)
        invoice = replace(
            invoice,
            skonto_days=reading.days,
            skonto_percent=reading.percent,
            skonto_source=reading.source,
        )

    order = orders.get(invoice.purchase_order) if invoice.purchase_order else None
    ordered = order_quantities(order) if order else {}
    prices = order_prices(order) if order else {}

    delivered = {}
    for note in notes.values():
        if note.get("purchase_order") != invoice.purchase_order:
            continue
        for description, quantity, *_ in note["lines"]:
            delivered[description] = delivered.get(description, Decimal("0")) + Decimal(str(quantity))

    status, findings = check_invoice(
        invoice, suppliers[invoice.supplier_name], ordered, seen, today,
        delivered=delivered, already_invoiced=already_invoiced, agreed_prices=prices,
    )
    return status, findings, invoice


def process_folder(folder, today, master=MASTER, read_terms=None):
    """Process every document in order, carrying duplicate history forward.

    Returns (id, status, findings, invoice). The invoice is None when the
    document could not be read.
    """
    suppliers, orders, notes = load_master(master)
    index = json.loads((Path(folder).parent / "index.json").read_text())

    seen, results = {}, []
    for row in index:
        status, findings, invoice = process(
            Path(folder) / row["file"], suppliers, orders, notes, today, seen,
            read_terms=read_terms,
        )
        results.append((row["id"], status, findings, invoice))

        # Only a sound invoice goes into the history. Recording a rejected one
        # would make the correction that follows it look like a duplicate.
        if invoice is not None and status != "FEHLER":
            seen[(invoice.supplier_name, invoice.invoice_number)] = invoice.stated_gross

    return results
