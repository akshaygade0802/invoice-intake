"""Run the checker from the command line.

    python run.py testdata/invoices                  the whole folder
    python run.py testdata/invoices/INV-001_...pdf   one document, in full

An optional second argument fixes the date, for repeatable output:

    python run.py testdata/invoices 2026-12-08

Add --model to let the local model read free-text payment terms.
Add --export FILE to write the approved bookings as a DATEV Buchungsstapel.
"""

import sys
from datetime import date
from pathlib import Path

import datev
from model import ModelUnavailable, load_cache, read_skonto, save_cache
from pipeline import (
    load_datev_config,
    load_master,
    load_raw_suppliers,
    process,
    process_folder,
    skonto_amount,
)

MARK = {
    "GEPRUEFT": "ok  ",
    "GEPRUEFT_MIT_HINWEIS": "hint",
    "FEHLER": "FAIL",
    "PRUEFUNG_NOETIG": "?   ",
}


def run_folder(folder: Path, today: date, read_terms=None, export_to=None) -> int:
    results = process_folder(folder, today, read_terms=read_terms)
    counts = {}

    print(f"\n{len(results)} documents in {folder}\n")
    for invoice_id, status, findings, _invoice in results:
        counts[status] = counts.get(status, 0) + 1
        codes = ", ".join(f.code for f in findings) or "-"
        print(f"  {MARK[status]}  {invoice_id:<9} {status:<21} {codes}")

    print()
    for status in ("GEPRUEFT", "GEPRUEFT_MIT_HINWEIS", "FEHLER", "PRUEFUNG_NOETIG"):
        if status in counts:
            print(f"  {counts[status]:>3}  {status}")

    needs_a_person = counts.get("FEHLER", 0) + counts.get("PRUEFUNG_NOETIG", 0)
    print(f"\n  {needs_a_person} of {len(results)} need a person.")

    cached = sum(
        1 for _i, _s, _f, inv in results
        if inv is not None and inv.skonto_source == "cache"
    )
    if cached:
        print(f"  {cached} Skonto reading(s) came from the cache, not a live model.")

    if export_to:
        raw = load_raw_suppliers()
        rows = [
            (invoice, raw[invoice.supplier_name], status, skonto_amount(invoice, findings))
            for _id, status, findings, invoice in results
            if invoice is not None
        ]
        written = datev.write(export_to, rows, load_datev_config())
        held = sum(1 for _i, s, _f, _inv in results if s not in datev.EXPORTABLE)
        print(f"  {written} bookings written to {export_to}; {held} held back.")

    print()
    return 1 if needs_a_person else 0


def run_one(path: Path, today: date, read_terms=None) -> int:
    suppliers, orders, notes = load_master()
    status, findings, invoice = process(
        path, suppliers, orders, notes, today, read_terms=read_terms
    )

    print(f"\n{path.name}")
    print(f"  status   {status}")

    if invoice is None:
        print()
        for finding in findings:
            print(f"  ! {finding.code}")
            print(f"    {finding.message}")
        print()
        return 1

    print(f"  supplier {invoice.supplier_name}")
    print(f"  number   {invoice.invoice_number}        date  {invoice.invoice_date}")
    print(f"  order    {invoice.purchase_order or '-'}")
    print(f"  net      {invoice.stated_net:>12}")
    print(f"  VAT      {invoice.stated_vat:>12}")
    print(f"  gross    {invoice.stated_gross:>12}")
    print(f"  13b      {'yes' if invoice.reverse_charge_note else 'no'}")

    if invoice.skonto_source:
        print(f"  Skonto read from: {invoice.skonto_source}")

    print("\n  lines")
    for line in invoice.lines:
        print(f"    {line.description:<28} {line.quantity:>8} {line.unit:<6}"
              f" {line.unit_price:>9} {line.vat_rate:>3}%  = {line.amount:>10}")
    total = sum(line.amount for line in invoice.lines)
    print(f"    {'':<28} {'':>8} {'':<6} {'':>9} {'':>4}    {total:>10}")

    if findings:
        print("\n  findings")
        for finding in findings:
            print(f"    ! {finding.code}")
            print(f"      {finding.message}")
    else:
        print("\n  nothing to report")

    print()
    return 1 if status in ("FEHLER", "PRUEFUNG_NOETIG") else 0


def _no_model(prompt):
    """Stand-in for Ollama when it is not available. Cache hits still work."""
    raise ModelUnavailable("no model on this machine")


def main() -> int:
    argv = sys.argv[1:]

    export_to = None
    if "--export" in argv:
        at = argv.index("--export")
        export_to = argv[at + 1] if at + 1 < len(argv) else "EXTF_Buchungsstapel.csv"
        argv = argv[:at] + argv[at + 2:]

    args = [a for a in argv if a != "--model"]

    # The cache lets a machine without Ollama show a Skonto it has seen
    # before. Every answer in it is labelled, and nothing in it is trusted
    # more than a fresh one: the same range checks apply.
    cache = load_cache()
    live_model = "--model" in argv

    if live_model:
        read_terms = lambda terms: read_skonto(terms, cache=cache)
    elif cache:
        read_terms = lambda terms: read_skonto(terms, ask=_no_model, cache=cache)
    else:
        read_terms = None

    if not args:
        print(__doc__)
        return 2

    target = Path(args[0])
    today = date.fromisoformat(args[1]) if len(args) > 1 else date.today()

    if not target.exists():
        print(f"not found: {target}")
        return 2

    if target.is_dir():
        code = run_folder(target, today, read_terms, export_to)
        if live_model:
            save_cache(cache)
        return code

    if export_to:
        print("--export works on a folder, not a single document.")
        return 2
    return run_one(target, today, read_terms)


if __name__ == "__main__":
    sys.exit(main())
