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
    "accounts": {
        "bauleistung": {"konto": "3120", "bu": "94"},
        "19": {"konto": "3400", "bu": ""},
        "7": {"konto": "3300", "bu": ""},
    },
}

NORMAL = {"kreditor": "70002", "bauleistung": False}
BAU = {"kreditor": "70005", "bauleistung": True}


def invoice(lines, net, vat, gross, number="R-1"):
    return Invoice(
        "Eine Firma GmbH", number, date(2026, 12, 5), "PO-1", lines,
        Decimal(net), Decimal(vat), Decimal(gross), reverse_charge_note=False,
    )


def line(amount, rate):
    return Line("x", Decimal("1"), "Stk", Decimal(amount), Decimal(rate),
                stated_amount=Decimal(amount))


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
    rows = bookings(datev.build([(inv, NORMAL, "GEPRUEFT", None)], CONFIG))
    assert len(rows) == 1

    f = rows[0].split(";")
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

    first, second = (r.split(";") for r in rows)
    assert (first[0], first[6]) == ("380,92", "3300")    # 356 + 7%
    assert (second[0], second[6]) == ("119,00", "3400")  # 100 + 19%


def test_a_bauleistung_books_to_the_13b_account():
    inv = invoice([line("6510.00", "0")], "6510.00", "0.00", "6510.00")
    f = bookings(datev.build([(inv, BAU, "GEPRUEFT", None)], CONFIG))[0].split(";")
    assert f[6] == "3120"     # Bauleistungen §13b
    assert f[8] == "94"       # the tax key that makes DATEV book both sides


def test_the_skonto_appears_once_not_on_every_line():
    # Put it on both lines of a split invoice and DATEV deducts it twice.
    inv = invoice(
        [line("356.00", "7"), line("100.00", "19")],
        "456.00", "43.92", "499.92",
    )
    rows = bookings(datev.build([(inv, NORMAL, "GEPRUEFT", Decimal("9.99"))], CONFIG))
    assert [r.split(";")[12] for r in rows] == ["9,99", ""]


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
    lines = [l for l in datev.build([(inv, NORMAL, "GEPRUEFT", None)], CONFIG).split("\r\n") if l]

    assert lines[0].split(";")[0] == "EXTF"
    assert lines[0].split(";")[2] == "21"              # Buchungsstapel
    assert len(lines[0].split(";")) == 31              # header fields
    assert lines[1].startswith("Umsatz (ohne Soll/Haben-Kz);")
    assert all(len(l.split(";")) == 125 for l in lines[1:])


def test_an_unconfigured_vat_rate_is_refused():
    # Better to stop than to book 16% VAT to whatever account sorts first.
    inv = invoice([line("100.00", "16")], "100.00", "16.00", "116.00")
    with pytest.raises(KeyError):
        datev.build([(inv, NORMAL, "GEPRUEFT", None)], CONFIG)
