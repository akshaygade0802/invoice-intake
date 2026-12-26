"""Run the checker from the command line.

    python run.py testdata/invoices                  the whole folder
    python run.py testdata/invoices/INV-001_...pdf   one document, in full

An optional second argument fixes the date, for repeatable output:

    python run.py testdata/invoices 2026-12-08
"""

import sys
from datetime import date
from pathlib import Path

from pipeline import load_master, process, process_folder

MARK = {
    "GEPRUEFT": "ok  ",
    "GEPRUEFT_MIT_HINWEIS": "hint",
    "FEHLER": "FAIL",
    "PRUEFUNG_NOETIG": "?   ",
}


def run_folder(folder: Path, today: date) -> int:
    results = process_folder(folder, today)
    counts = {}

    print(f"\n{len(results)} documents in {folder}\n")
    for invoice_id, status, findings in results:
        counts[status] = counts.get(status, 0) + 1
        codes = ", ".join(f.code for f in findings) or "-"
        print(f"  {MARK[status]}  {invoice_id:<9} {status:<21} {codes}")

    print()
    for status in ("GEPRUEFT", "GEPRUEFT_MIT_HINWEIS", "FEHLER", "PRUEFUNG_NOETIG"):
        if status in counts:
            print(f"  {counts[status]:>3}  {status}")

    needs_a_person = counts.get("FEHLER", 0) + counts.get("PRUEFUNG_NOETIG", 0)
    print(f"\n  {needs_a_person} of {len(results)} need a person.\n")
    return 1 if needs_a_person else 0


def run_one(path: Path, today: date) -> int:
    suppliers, orders, notes = load_master()
    status, findings, invoice = process(path, suppliers, orders, notes, today)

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
    print(f"  §13b     {'yes' if invoice.reverse_charge_note else 'no'}")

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


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2

    target = Path(sys.argv[1])
    today = date.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else date.today()

    if not target.exists():
        print(f"not found: {target}")
        return 2

    return run_folder(target, today) if target.is_dir() else run_one(target, today)


if __name__ == "__main__":
    sys.exit(main())