from datetime import date
from decimal import Decimal

import pytest

import datev
from rules import Invoice, Line

CONFIG = {
    "berater": 1234567,
    "mandant": 54321,
    "wirtschaftsjahr_beginn": 20260101,
    "sachkontenlaenge": 4,
    "bezeichnung": "Eingangsrechnungen Bau",
    "accounts": {
        "bauleistung": {"konto": "3120", "bu": "94"},
        "19": {"konto": "3400", "bu": ""},
        "7": {"konto": "3300", "bu": ""},
    },
}

NORMAL = {"kreditor": "70002", "bauleistung": False}
BAU = {"kreditor": "70005", "bauleistung": True}


def invoice(lines, net, vat, gross, number="R-1", supplier="Eine Firma GmbH"):
    return Invoice(
        supplier, number, date(2026, 12, 5), "PO-1", lines,
        Decimal(net), Decimal(vat), Decimal(gross), reverse_charge_note=False,
    )


def line(amount, rate):
    return Line("x", Decimal("1"), "Stk", Decimal(amount), Decimal(rate),
                stated_amount=Decimal(amount))


def fields(row):
    """Split a line and strip DATEV's quotes, so assertions stay readable."""
    out = []
    for value in row.split(";"):
        if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
            out.append(value[1:-1].replace('""', '"'))
        else:
            out.append(value)
    return out


def bookings(text):
    return [l for l in text.split("\r\n") if l][2:]


def test_german_amounts():
    assert datev.german_amount(Decimal("1234.56")) == "1234,56"
    assert datev.german_amount(Decimal("830.00")) == "830,00"
    assert datev.german_amount(Decimal("-100.00")) == "100,00"   # sign lives in S/H


def test_beleg_date_is_day_and_month_only():
    # The year comes from the Wirtschaftsjahr in the header.
    assert datev.beleg_date(date(2026, 12, 5)) == "0512"
    assert datev.beleg_date(date(2026, 1, 31)) == "3101"


def test_a_clean_invoice_is_one_booking():
    inv = invoice([line("1000.00", "19")], "1000.00", "190.00", "1190.00")
    text = datev.build([(inv, NORMAL, "GEPRUEFT", None)], CONFIG)
    rows = bookings(text)
    assert len(rows) == 1

    f = fields(rows[0])
    assert f[0] == "1190,00"      # gross, positive
    assert f[1] == "S"            # expense in Soll
    assert f[6] == "3400"         # expense account
    assert f[7] == "70002"        # creditor
    assert f[9] == "0512"         # Belegdatum TTMM
    assert f[10] == "R-1"         # Belegfeld 1 is the invoice number


def test_two_vat_rates_become_two_bookings():
    # INV-004: a hotel bills 7% on the rooms and 19% on the parking. One
    # booking line carries one rate, so this is two bookings.
    inv = invoice(
        [line("356.00", "7"), line("100.00", "19")],
        "456.00", "43.92", "499.92",
    )
    rows = bookings(datev.build([(inv, NORMAL, "GEPRUEFT", None)], CONFIG))
    assert len(rows) == 2

    first, second = (fields(r) for r in rows)
    assert (first[0], first[6]) == ("380,92", "3300")    # 356 + 7%
    assert (second[0], second[6]) == ("119,00", "3400")  # 100 + 19%


def test_a_bauleistung_books_to_the_13b_account():
    inv = invoice([line("6510.00", "0")], "6510.00", "0.00", "6510.00")
    f = fields(bookings(datev.build([(inv, BAU, "GEPRUEFT", None)], CONFIG))[0])
    assert f[6] == "3120"     # Bauleistungen §13b
    assert f[8] == "94"       # the tax key that makes DATEV book both sides


def test_the_skonto_appears_once_not_on_every_line():
    # Put it on both lines of a split invoice and DATEV deducts it twice.
    inv = invoice(
        [line("356.00", "7"), line("100.00", "19")],
        "456.00", "43.92", "499.92",
    )
    rows = bookings(datev.build([(inv, NORMAL, "GEPRUEFT", Decimal("9.99"))], CONFIG))
    skontos = [fields(r)[12] for r in rows]
    assert skontos == ["9,99", ""]


@pytest.mark.parametrize("status", ["FEHLER", "PRUEFUNG_NOETIG"])
def test_an_invoice_that_failed_never_reaches_the_books(status):
    good = invoice([line("100.00", "19")], "100.00", "19.00", "119.00", "GOOD-1")
    bad = invoice([line("100.00", "19")], "100.00", "19.00", "119.00", "BAD-1")
    rows = bookings(datev.build(
        [(good, NORMAL, "GEPRUEFT", None), (bad, NORMAL, status, None)], CONFIG
    ))
    assert len(rows) == 1
    assert "GOOD-1" in rows[0]
    assert "BAD-1" not in rows[0]


def test_nothing_to_export_is_an_error_not_an_empty_file():
    # An empty Buchungsstapel imported into DATEV looks like a successful run
    # that booked nothing. Better to refuse.
    inv = invoice([line("100.00", "19")], "100.00", "19.00", "119.00")
    with pytest.raises(ValueError):
        datev.build([(inv, NORMAL, "FEHLER", None)], CONFIG)


def test_every_line_has_the_right_shape():
    inv = invoice([line("1000.00", "19")], "1000.00", "190.00", "1190.00")
    text = datev.build([(inv, NORMAL, "GEPRUEFT", None)], CONFIG)
    lines = [l for l in text.split("\r\n") if l]

    assert fields(lines[0])[0] == "EXTF"
    assert fields(lines[0])[2] == "21"                 # Buchungsstapel
    assert len(lines[0].split(";")) == 31              # header fields
    assert fields(lines[1])[0] == "Umsatz (ohne Soll/Haben-Kz)"
    assert all(len(l.split(";")) == 125 for l in lines[1:])


def test_an_unconfigured_vat_rate_is_refused():
    # Better to stop than to book 16% VAT to whatever account sorts first.
    inv = invoice([line("100.00", "16")], "100.00", "16.00", "116.00")
    with pytest.raises(KeyError):
        datev.build([(inv, NORMAL, "GEPRUEFT", "")], CONFIG)


# --- the two things DATEV refuses a file for -------------------------------
#
# Both of these were wrong once. The header was out by one field from
# position 18 onward, which put the currency in a reserved field, and no text
# field was quoted. Neither showed up in any other test, because every other
# test reads the file by splitting on semicolons, which works perfectly well
# on a file DATEV would reject. These two pin the format itself.


def test_the_header_fields_sit_where_datev_expects_them():
    inv = invoice([line("1000.00", "19")], "1000.00", "190.00", "1190.00")
    text = datev.build([(inv, NORMAL, "GEPRUEFT", None)], CONFIG,
                       created="20261227120000000")
    f = fields(text.split("\r\n")[0])

    # Field numbers from DATEV's published header layout, minus one.
    assert f[0] == "EXTF"                     # 1  Kennzeichen
    assert f[1] == "700"                      # 2  Versionsnummer
    assert f[2] == "21"                       # 3  Formatkategorie
    assert f[3] == "Buchungsstapel"           # 4  Formatname
    assert f[4] == "13"                       # 5  Formatversion
    assert f[5] == "20261227120000000"        # 6  erzeugt am
    assert f[10] == "1234567"                 # 11 Beraternummer
    assert f[11] == "54321"                   # 12 Mandantennummer
    assert f[12] == "20260101"                # 13 Wirtschaftsjahresbeginn
    assert f[13] == "4"                       # 14 Sachkontenlänge
    assert f[14] == "20261205"                # 15 Datum von
    assert f[15] == "20261205"                # 16 Datum bis
    assert f[16] == "Eingangsrechnungen Bau"  # 17 Bezeichnung
    assert f[18] == "1"                       # 19 Buchungstyp (Fibu)
    assert f[20] == "0"                       # 21 Festschreibung
    assert f[21] == "EUR"                     # 22 Währungskennzeichen


def test_text_is_quoted_and_numbers_are_not():
    inv = invoice([line("1000.00", "19")], "1000.00", "190.00", "1190.00")
    text = datev.build([(inv, NORMAL, "GEPRUEFT", None)], CONFIG)
    header, _, booking = [l for l in text.split("\r\n") if l]

    assert header.startswith('"EXTF";700;21;"Buchungsstapel";13;')

    raw = booking.split(";")
    assert raw[0] == "1190,00"     # Umsatz is a number: no quotes
    assert raw[1] == '"S"'         # Soll/Haben is text: quoted
    assert raw[2] == '"EUR"'       # WKZ is text: quoted
    assert raw[6] == "3400"        # Konto is a number
    assert raw[9] == "0512"        # Belegdatum is a number
    assert raw[10] == '"R-1"'      # Belegfeld 1 is text
    assert raw[13].startswith('"Eine Firma GmbH')   # Buchungstext is text


def test_a_quote_in_a_supplier_name_is_doubled_not_left_loose():
    # A stray quote would otherwise end the field early and shift every
    # column after it.
    inv = invoice([line("100.00", "19")], "100.00", "19.00", "119.00",
                  supplier='Bau "Zum Anker" GmbH')
    booking = bookings(datev.build([(inv, NORMAL, "GEPRUEFT", None)], CONFIG))[0]

    assert '"Bau ""Zum Anker"" GmbH PO-1"' in booking
    assert len(booking.split(";")) == 125        # nothing shifted
    assert fields(booking)[13] == 'Bau "Zum Anker" GmbH PO-1'