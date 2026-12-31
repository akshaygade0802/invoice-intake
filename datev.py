"""Write an approved invoice batch as a DATEV Buchungsstapel.

This is where the work leaves the system. A reviewer's approval does nothing
until the booking reaches the accounting software, and in Germany that almost
always means DATEV.

The file is an EXTF CSV: one header line describing the client and the period,
one line of column names, then one line per booking. Semicolons, Windows-1252,
amounts positive with a decimal comma, and the direction carried by a separate
Soll/Haben flag rather than a minus sign.

DATEV's own rule for the format is that text fields are wrapped in double
quotes and numeric fields are not, so the two kinds are kept apart here
deliberately: a plain str is text and is quoted, a Raw is written as it
stands, and None is an empty numeric field. A quote inside a text field is
doubled, which is what DATEV expects.

One invoice can produce more than one booking. A line carries a single tax
rate, so an invoice with 7% and 19% on it becomes two bookings.

Only GEPRUEFT and GEPRUEFT_MIT_HINWEIS are exported. An invoice with a FEHLER,
or one nobody could read, has no business in the books.
"""

import io
from collections import defaultdict
from datetime import date
from decimal import Decimal

FORMAT_VERSION = 700          # 700 = current Buchungsstapel header
DATA_CATEGORY = 21            # 21 = Buchungsstapel
FORMAT_VERSION_DETAIL = 13    # field 5: version of the Buchungsstapel layout
HEADER_FIELDS = 31
FIELDS_PER_LINE = 125
ENCODING = "cp1252"

EXPORTABLE = ("GEPRUEFT", "GEPRUEFT_MIT_HINWEIS")

COLUMNS = [
    "Umsatz (ohne Soll/Haben-Kz)", "Soll/Haben-Kennzeichen", "WKZ Umsatz",
    "Kurs", "Basis-Umsatz", "WKZ Basis-Umsatz", "Konto",
    "Gegenkonto (ohne BU-Schlüssel)", "BU-Schlüssel", "Belegdatum",
    "Belegfeld 1", "Belegfeld 2", "Skonto", "Buchungstext",
]


class Raw(str):
    """A value already in its final form: written without surrounding quotes.

    Amounts and dates are built as text here ('6510,00', '1012') but DATEV
    counts them as numbers, so they must not be quoted.
    """


def render(value) -> str:
    """One field, quoted or not according to DATEV's rule."""
    if value is None:
        return ""
    if isinstance(value, Raw):
        return str(value)
    if isinstance(value, str):
        return '"' + value.replace('"', '""') + '"'
    return str(value)


def render_line(fields) -> str:
    return ";".join(render(f) for f in fields)


def german_amount(value: Decimal) -> Raw:
    """1234.56 -> '1234,56'. Positive, decimal comma, no thousands separator."""
    return Raw(f"{abs(value):.2f}".replace(".", ","))


def beleg_date(value: date) -> Raw:
    """DATEV wants TTMM. The year comes from the Wirtschaftsjahr in the header."""
    return Raw(f"{value.day:02d}{value.month:02d}")


def header_line(config, first: date, last: date, created: str) -> list:
    """The 31-field line that tells DATEV whose books these are.

    The positions below are field numbers minus one. They are easy to get
    wrong by one, and a header that is out by one puts the currency in a
    reserved field and the batch is refused, so test_datev.py pins them.
    """
    line = [None] * HEADER_FIELDS
    line[0] = "EXTF"                              # 1  Kennzeichen
    line[1] = FORMAT_VERSION                      # 2  Versionsnummer
    line[2] = DATA_CATEGORY                       # 3  Formatkategorie
    line[3] = "Buchungsstapel"                    # 4  Formatname
    line[4] = FORMAT_VERSION_DETAIL               # 5  Formatversion
    line[5] = Raw(created)                        # 6  erzeugt am
    line[7] = "RE"                                # 8  Herkunft (Rechnungswesen)
    line[8] = ""                                  # 9  exportiert von
    line[9] = ""                                  # 10 importiert von
    line[10] = config["berater"]                  # 11 Beraternummer
    line[11] = config["mandant"]                  # 12 Mandantennummer
    line[12] = config["wirtschaftsjahr_beginn"]   # 13 Wirtschaftsjahresbeginn
    line[13] = config["sachkontenlaenge"]         # 14 Sachkontenlänge
    line[14] = Raw(first.strftime("%Y%m%d"))      # 15 Datum von
    line[15] = Raw(last.strftime("%Y%m%d"))       # 16 Datum bis
    line[16] = config.get("bezeichnung", "Eingangsrechnungen")   # 17 Bezeichnung
    line[17] = ""                                 # 18 Diktatkürzel
    line[18] = 1                                  # 19 Buchungstyp: 1 = Fibu
    line[19] = 0                                  # 20 Rechnungslegungszweck
    line[20] = 0                                  # 21 Festschreibung off: the
                                                  #    accountant reviews the
                                                  #    batch before locking it
    line[21] = "EUR"                              # 22 Währungskennzeichen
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

        line = [None] * FIELDS_PER_LINE
        line[0] = german_amount(gross)             # 1  Umsatz
        line[1] = "S"                              # 2  expense Soll, creditor Haben
        line[2] = "EUR"                            # 3  WKZ Umsatz
        line[6] = Raw(str(account["konto"]))       # 7  Konto
        line[7] = Raw(str(supplier["kreditor"]))   # 8  Gegenkonto
        line[8] = str(account.get("bu", ""))       # 9  BU-Schlüssel (text)
        line[9] = beleg_date(invoice.invoice_date)  # 10 Belegdatum TTMM
        line[10] = invoice.invoice_number[:36]     # 11 Belegfeld 1

        # The Skonto belongs on one line only, or DATEV would deduct it twice.
        if skonto_amount and rate == groups[0][0]:
            line[12] = german_amount(skonto_amount)   # 13 Skonto

        text = f"{invoice.supplier_name} {invoice.purchase_order or ''}".strip()
        line[13] = text[:60]                       # 14 Buchungstext

        lines.append(line)

    return lines


def build(rows, config, created="20261227120000000") -> str:
    """rows: (invoice, supplier, status, skonto_amount) for each document."""
    exportable = [r for r in rows if r[2] in EXPORTABLE]

    if not exportable:
        raise ValueError("nothing to export: no invoice passed its checks")

    dates = [r[0].invoice_date for r in exportable]

    out = io.StringIO(newline="")
    out.write(render_line(header_line(config, min(dates), max(dates), created)))
    out.write("\r\n")

    columns = COLUMNS + [None] * (FIELDS_PER_LINE - len(COLUMNS))
    out.write(render_line(columns))
    out.write("\r\n")

    for invoice, supplier, status, skonto in exportable:
        for line in booking_lines(invoice, supplier, config, skonto):
            out.write(render_line(line))
            out.write("\r\n")

    return out.getvalue()


def write(path, rows, config, created="20261227120000000") -> int:
    """Write the batch. Returns how many bookings were written."""
    text = build(rows, config, created)
    with open(path, "w", encoding=ENCODING, newline="") as handle:
        handle.write(text)
    return text.count("\r\n") - 2