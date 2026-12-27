"""Write an approved invoice batch as a DATEV Buchungsstapel.

This is where the work leaves the system. A reviewer's approval does nothing
until the booking reaches the accounting software, and in Germany that almost
always means DATEV.

The file is an EXTF CSV: one header line describing the client and the period,
one line of column names, then one line per booking. Semicolons, Windows-1252,
amounts positive with a decimal comma, and the direction carried by a separate
Soll/Haben flag rather than a minus sign.

One invoice can produce more than one booking. A line carries a single tax
rate, so an invoice with 7% and 19% on it becomes two bookings.

Only GEPRUEFT and GEPRUEFT_MIT_HINWEIS are exported. An invoice with a FEHLER,
or one nobody could read, has no business in the books.
"""

import csv
import io
from collections import defaultdict
from datetime import date
from decimal import Decimal

FORMAT_VERSION = 700          # 700 = current Buchungsstapel header
DATA_CATEGORY = 21            # 21 = Buchungsstapel
FIELDS_PER_LINE = 125
ENCODING = "cp1252"

EXPORTABLE = ("GEPRUEFT", "GEPRUEFT_MIT_HINWEIS")

COLUMNS = [
    "Umsatz (ohne Soll/Haben-Kz)", "Soll/Haben-Kennzeichen", "WKZ Umsatz",
    "Kurs", "Basis-Umsatz", "WKZ Basis-Umsatz", "Konto",
    "Gegenkonto (ohne BU-Schlüssel)", "BU-Schlüssel", "Belegdatum",
    "Belegfeld 1", "Belegfeld 2", "Skonto", "Buchungstext",
]


def german_amount(value: Decimal) -> str:
    """1234.56 -> '1234,56'. Positive, decimal comma, no thousands separator."""
    return f"{abs(value):.2f}".replace(".", ",")


def beleg_date(value: date) -> str:
    """DATEV wants TTMM. The year comes from the Wirtschaftsjahr in the header."""
    return f"{value.day:02d}{value.month:02d}"


def header_line(config, first: date, last: date, created: str) -> list:
    """The 31-field line that tells DATEV whose books these are."""
    line = [""] * 31
    line[0] = "EXTF"
    line[1] = FORMAT_VERSION
    line[2] = DATA_CATEGORY
    line[3] = "Buchungsstapel"
    line[4] = 13
    line[5] = created
    line[10] = config["berater"]
    line[11] = config["mandant"]
    line[12] = config["wirtschaftsjahr_beginn"]
    line[13] = config["sachkontenlaenge"]
    line[14] = first.strftime("%Y%m%d")
    line[15] = last.strftime("%Y%m%d")
    line[16] = config.get("bezeichnung", "Eingangsrechnungen")
    line[19] = 1                  # 1 = Finanzbuchführung
    line[21] = 0                  # Festschreibung off: the accountant reviews
                                  # the batch before locking it
    line[22] = "EUR"
    return line


def by_vat_rate(invoice):
    """Split an invoice into one group per VAT rate.

    A booking line carries one rate. Hotel Adler bills 7% on the rooms and 19%
    on the parking, so that invoice is two bookings, not one.
    """
    nets = defaultdict(Decimal)
    for item in invoice.lines:
        nets[item.vat_rate] += item.amount

    groups = []
    for rate in sorted(nets):
        net = nets[rate]
        vat = (net * rate / Decimal("100")).quantize(Decimal("0.01"))
        groups.append((rate, net, (net + vat).quantize(Decimal("0.01"))))
    return groups


def account_for(rate, supplier, config):
    """Which expense account and tax key this rate books to.

    These come from configuration, never from the code. A chart of accounts
    belongs to the client and their Steuerberater, and the right combination
    depends on how their DATEV is set up.
    """
    if supplier.get("bauleistung"):
        return config["accounts"]["bauleistung"]

    key = str(int(rate))
    if key not in config["accounts"]:
        raise KeyError(f"no account configured for {key}% VAT")
    return config["accounts"][key]


def booking_lines(invoice, supplier, config, skonto_amount=None) -> list:
    """One invoice, one booking per tax rate."""
    lines = []
    groups = by_vat_rate(invoice)

    for rate, net, gross in groups:
        account = account_for(rate, supplier, config)

        line = [""] * FIELDS_PER_LINE
        line[0] = german_amount(gross)
        line[1] = "S"                        # expense in Soll, creditor in Haben
        line[2] = "EUR"
        line[6] = account["konto"]
        line[7] = supplier["kreditor"]
        line[8] = account.get("bu", "")
        line[9] = beleg_date(invoice.invoice_date)
        line[10] = invoice.invoice_number[:36]

        # The Skonto belongs on one line only, or DATEV would deduct it twice.
        if skonto_amount and rate == groups[0][0]:
            line[12] = german_amount(skonto_amount)

        text = f"{invoice.supplier_name} {invoice.purchase_order or ''}".strip()
        line[13] = text[:60]

        lines.append(line)

    return lines


def build(rows, config, created="20261227120000000") -> str:
    """rows: (invoice, supplier, status, skonto_amount) for each document."""
    exportable = [r for r in rows if r[2] in EXPORTABLE]

    if not exportable:
        raise ValueError("nothing to export: no invoice passed its checks")

    dates = [r[0].invoice_date for r in exportable]

    out = io.StringIO()
    writer = csv.writer(out, delimiter=";", quoting=csv.QUOTE_MINIMAL,
                        lineterminator="\r\n")
    writer.writerow(header_line(config, min(dates), max(dates), created))
    writer.writerow(COLUMNS + [""] * (FIELDS_PER_LINE - len(COLUMNS)))

    for invoice, supplier, status, skonto in exportable:
        for line in booking_lines(invoice, supplier, config, skonto):
            writer.writerow(line)

    return out.getvalue()


def write(path, rows, config, created="20261227120000000") -> int:
    """Write the batch. Returns how many bookings were written."""
    text = build(rows, config, created)
    with open(path, "w", encoding=ENCODING, newline="") as handle:
        handle.write(text)
    return text.count("\r\n") - 2
