"""The HTTP service behind the review screen.

Reading twelve documents takes a few seconds, most of it OCR, so the queue is
built once at startup and held in memory. Corrections re-run the checks for
that one invoice rather than the whole folder.

Correcting a field re-runs every check. A corrected net total changes whether
the lines add up, whether the gross is right, and whether a Skonto is worth
taking. Showing the old verdict next to a new number would be worse than
showing nothing.
"""

import io
import json
from dataclasses import replace
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_file

import datev
import store
from model import ModelUnavailable, load_cache, read_skonto
from pipeline import (
    load_datev_config,
    load_master,
    load_raw_suppliers,
    order_prices,
    order_quantities,
    process,
    skonto_amount,
)
from rules import check_invoice

HERE = Path(__file__).parent
INVOICES = HERE / "testdata" / "invoices"
TODAY = date(2026, 12, 8)      # fixed so the demo reads the same every day

# Only these may be corrected, and each one says how to read the new value.
# A whitelist, not a blacklist: nobody gets to set skonto_source by hand.
CORRECTABLE = {
    "invoice_number": str,
    "invoice_date": date.fromisoformat,
    "purchase_order": str,
    "stated_net": Decimal,
    "stated_vat": Decimal,
    "stated_gross": Decimal,
}

app = Flask(__name__, static_folder=str(HERE / "frontend" / "dist"),
            static_url_path="")

STATE = {}


def _no_model(prompt):
    raise ModelUnavailable("no model on this machine")


def build_state():
    suppliers, orders, notes = load_master()
    cache = load_cache()
    read_terms = (lambda t: read_skonto(t, ask=_no_model, cache=cache)) if cache else None

    index = json.loads((INVOICES.parent / "index.json").read_text())

    seen, results = {}, {}
    for row in index:
        path = INVOICES / row["file"]
        status, findings, invoice = process(
            path, suppliers, orders, notes, TODAY, seen, read_terms=read_terms
        )
        results[row["id"]] = {
            "status": status, "findings": findings,
            "invoice": invoice, "file": row["file"],
        }
        if invoice is not None and status != "FEHLER":
            seen[(invoice.supplier_name, invoice.invoice_number)] = invoice.stated_gross

    STATE.update(
        results=results, suppliers=suppliers, orders=orders,
        notes=notes, raw_suppliers=load_raw_suppliers(),
    )
    apply_corrections()


def apply_corrections():
    """Lay the reviewers' corrections back over what was extracted.

    Every restart re-reads the twelve documents, which gives back the
    extracted values. Without this step a restart would quietly undo every
    correction while still showing it in the history, which is the worst of
    both: the screen would disagree with its own audit trail.

    The documents are the raw material, the corrections table is what people
    decided, and what the screen shows is the two laid on top of each other.
    Neither copy is overwritten, so 'what did it read' and 'what did we agree
    it was' are both still answerable.
    """
    connection = store.connect()
    try:
        saved = store.latest_corrections(connection)
    finally:
        connection.close()

    for invoice_id, changes in saved.items():
        row = STATE["results"].get(invoice_id)
        if row is None or row["invoice"] is None:
            continue

        fields = {}
        for field, raw in changes.items():
            convert = CORRECTABLE.get(field)
            if convert is None:          # a field that is no longer correctable
                continue
            try:
                fields[field] = convert(raw)
            except (ValueError, InvalidOperation):
                continue                 # a value the current code can't parse
        if fields:
            row["invoice"] = replace(row["invoice"], **fields)

    # Corrections move amounts about, and one invoice's amount is what another
    # is compared against for duplicates, so every invoice is judged again.
    for invoice_id, row in STATE["results"].items():
        if row["invoice"] is not None:
            recheck(invoice_id)


def seen_apart_from(invoice_id):
    """Duplicate history, leaving this invoice out of its own comparison."""
    out = {}
    for other_id, row in STATE["results"].items():
        if other_id == invoice_id or row["invoice"] is None:
            continue
        if row["status"] == "FEHLER":
            continue
        inv = row["invoice"]
        out[(inv.supplier_name, inv.invoice_number)] = inv.stated_gross
    return out


def recheck(invoice_id):
    row = STATE["results"][invoice_id]
    invoice = row["invoice"]

    order = STATE["orders"].get(invoice.purchase_order) if invoice.purchase_order else None
    delivered = {}
    for note in STATE["notes"].values():
        if note.get("purchase_order") != invoice.purchase_order:
            continue
        for description, quantity, *_ in note["lines"]:
            delivered[description] = delivered.get(description, Decimal("0")) + Decimal(str(quantity))

    status, findings = check_invoice(
        invoice, STATE["suppliers"][invoice.supplier_name],
        order_quantities(order) if order else {},
        seen_apart_from(invoice_id), TODAY,
        delivered=delivered,
        agreed_prices=order_prices(order) if order else {},
    )
    row["status"], row["findings"] = status, findings
    return status, findings


def as_json(invoice):
    if invoice is None:
        return None
    return {
        "supplier_name": invoice.supplier_name,
        "invoice_number": invoice.invoice_number,
        "invoice_date": invoice.invoice_date.isoformat(),
        "purchase_order": invoice.purchase_order,
        "stated_net": str(invoice.stated_net),
        "stated_vat": str(invoice.stated_vat),
        "stated_gross": str(invoice.stated_gross),
        "reverse_charge_note": invoice.reverse_charge_note,
        "payment_terms": invoice.payment_terms,
        "skonto_days": invoice.skonto_days,
        "skonto_percent": str(invoice.skonto_percent),
        "skonto_source": invoice.skonto_source,
        "lines": [
            {
                "description": l.description,
                "quantity": str(l.quantity),
                "unit": l.unit,
                "unit_price": str(l.unit_price),
                "vat_rate": str(l.vat_rate),
                "amount": str(l.amount),
            }
            for l in invoice.lines
        ],
    }


def findings_json(findings):
    return [{"code": f.code, "message": f.message, "hard": f.hard} for f in findings]


@app.get("/api/health")
def health():
    return jsonify(ok=True, invoices=len(STATE.get("results", {})))


@app.get("/api/queue")
def queue():
    connection = store.connect()
    approved = store.approved_ids(connection)
    connection.close()

    return jsonify([
        {
            "id": invoice_id,
            "file": row["file"],
            "status": row["status"],
            "findings": [f.code for f in row["findings"]],
            "supplier": row["invoice"].supplier_name if row["invoice"] else None,
            "gross": str(row["invoice"].stated_gross) if row["invoice"] else None,
            "approved": invoice_id in approved,
            "readable": row["invoice"] is not None,
        }
        for invoice_id, row in STATE["results"].items()
    ])


@app.get("/api/invoices/<invoice_id>")
def one(invoice_id):
    row = STATE["results"].get(invoice_id) or abort(404)
    connection = store.connect()
    out = {
        "id": invoice_id,
        "file": row["file"],
        "status": row["status"],
        "findings": findings_json(row["findings"]),
        "fields": as_json(row["invoice"]),
        "corrections": store.corrections_for(connection, invoice_id),
        "approved": invoice_id in store.approved_ids(connection),
    }
    connection.close()
    return jsonify(out)


@app.get("/api/invoices/<invoice_id>/document")
def document(invoice_id):
    row = STATE["results"].get(invoice_id) or abort(404)
    return send_file(INVOICES / row["file"])


@app.post("/api/invoices/<invoice_id>/corrections")
def correct(invoice_id):
    row = STATE["results"].get(invoice_id) or abort(404)
    if row["invoice"] is None:
        abort(409, "this document could not be read, so there is nothing to correct")

    body = request.get_json(silent=True) or {}
    field, value = body.get("field"), body.get("value")

    if field not in CORRECTABLE:
        abort(400, f"cannot correct {field!r}")
    if value is None or str(value).strip() == "":
        abort(400, "a correction needs a value")

    try:
        parsed = CORRECTABLE[field](str(value).strip())
    except (ValueError, InvalidOperation):
        abort(400, f"{value!r} is not a valid {field}")

    before = getattr(row["invoice"], field)
    row["invoice"] = replace(row["invoice"], **{field: parsed})

    connection = store.connect()
    store.record_correction(
        connection, invoice_id, field, str(before), str(parsed),
        source=row["invoice"].skonto_source or None, who=body.get("who"),
    )
    connection.close()

    # A correction changes the numbers, so every check runs again.
    status, findings = recheck(invoice_id)

    return jsonify(
        id=invoice_id, field=field, was=str(before), now=str(parsed),
        status=status, findings=findings_json(findings),
    )


@app.post("/api/invoices/<invoice_id>/approve")
def approve(invoice_id):
    row = STATE["results"].get(invoice_id) or abort(404)
    body = request.get_json(silent=True) or {}

    if row["status"] in ("FEHLER", "PRUEFUNG_NOETIG"):
        abort(409, f"{invoice_id} is {row['status']}; fix it before approving")

    connection = store.connect()
    store.record_approval(connection, invoice_id, "approved", body.get("who"))
    connection.close()
    return jsonify(id=invoice_id, approved=True, status=row["status"])


@app.post("/api/invoices/<invoice_id>/send-back")
def send_back(invoice_id):
    STATE["results"].get(invoice_id) or abort(404)
    body = request.get_json(silent=True) or {}
    connection = store.connect()
    store.record_approval(connection, invoice_id, "sent_back", body.get("who"))
    connection.close()
    return jsonify(id=invoice_id, approved=False)


@app.get("/api/export")
def export():
    connection = store.connect()
    approved = store.approved_ids(connection)
    connection.close()

    rows = [
        (row["invoice"], STATE["raw_suppliers"][row["invoice"].supplier_name],
         row["status"], skonto_amount(row["invoice"], row["findings"]))
        for invoice_id, row in STATE["results"].items()
        if invoice_id in approved and row["invoice"] is not None
    ]

    if not rows:
        abort(409, "nothing approved yet")

    text = datev.build(rows, load_datev_config())
    return send_file(
        io.BytesIO(text.encode(datev.ENCODING)),
        mimetype="text/csv",
        as_attachment=True,
        download_name="EXTF_Buchungsstapel.csv",
    )


@app.get("/api/corrections")
def corrections():
    connection = store.connect()
    out = {
        "all": store.all_corrections(connection),
        "by_field": store.corrections_by_field(connection),
    }
    connection.close()
    return jsonify(out)


@app.get("/")
def index():
    target = Path(app.static_folder) / "index.html"
    if not target.exists():
        return jsonify(
            message="API is running. The React build is not here yet.",
            try_these=["/api/health", "/api/queue", "/api/invoices/INV-001"],
        )
    return app.send_static_file("index.html")


build_state()

if __name__ == "__main__":
    app.run(port=5000, debug=True)