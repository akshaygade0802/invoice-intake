#!/usr/bin/env python3
"""
generate.py
-----------
Builds the test set for the invoice intake project.

Twelve German construction invoices, every fault put in on purpose, plus the
master data they are checked against and the answers you expect to get back.

THE POINT
    The correct answer exists before any code reads a file. If the checker
    disagrees with expected.json, the checker is wrong - not the other way
    round. This is the same discipline as writing the rules before the reader.

FORMATS COVERED
    pdf        a normal digital PDF. pdfplumber reads it.
    zugferd    a PDF with the invoice XML embedded inside it. No OCR needed.
    xrechnung  pure XML, no PDF at all.
    scan       an image-only PDF. Readable, but only through OCR.
    photo      a bad phone photograph. Deliberately unreadable.

HONEST LIMITS
    The XML here follows the real CII element names and namespaces, so the
    paths you write against it will work on real files, but it is reduced.
    A real XRechnung carries far more. Whether a supplier's work counts as a
    Bauleistung under §13b is set in master_suppliers.json, not worked out
    from the line text - that judgement belongs to a human and a tax adviser.

RUN
    python3 generate.py
"""

from __future__ import annotations

import json
import random
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

import pikepdf

OUT = Path(__file__).parent
INVOICE_DIR = OUT / "invoices"
MASTER_DIR = OUT / "master"

FONT_REG = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"

BUYER = {
    "name": "Müller Bau GmbH",
    "address": "Gutenbergstraße 22, 60327 Frankfurt am Main",
    "tax_id": "DE298114772",
}


# ---------------------------------------------------------------------------
# Money. Never floats.
# ---------------------------------------------------------------------------

def money(value) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def de(value: Decimal) -> str:
    """German number format: 1.234,56"""
    s = f"{value:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


# ---------------------------------------------------------------------------
# Master data
# ---------------------------------------------------------------------------

SUPPLIERS = {
    "Schulz Gerüstbau GmbH": {
        "address": "Industriestraße 14, 65205 Wiesbaden",
        "tax_id": "DE812334901",
        "iban": "DE02 3005 0000 0001 2345 67",
        "bauleistung": True,       # §13b applies to their work
        "freistellung": False,     # no exemption certificate on file
        "po_required": True,
    },
    "BauStoff Nord GmbH": {
        "address": "Hafenweg 3, 20457 Hamburg",
        "tax_id": "DE114772301",
        "iban": "DE44 2005 0550 0012 3456 78",
        "bauleistung": False,
        "freistellung": True,
        "po_required": True,
    },
    "Hartmann Transport e.K.": {
        "address": "Am Westhafen 9, 60327 Frankfurt am Main",
        "tax_id": "DE255091334",
        "iban": "DE19 5005 0201 0000 9876 54",
        "bauleistung": False,
        "freistellung": True,
        "po_required": False,
    },
    "Hotel Adler Mainz": {
        "address": "Rheinstraße 8, 55116 Mainz",
        "tax_id": "DE233901447",
        "iban": "DE71 5505 0120 0000 4455 66",
        "bauleistung": False,
        "freistellung": True,
        "po_required": False,
    },
    "Aral Tankkarte": {
        "address": "Wittener Straße 45, 44789 Bochum",
        "tax_id": "DE119403118",
        "iban": "DE33 4305 0001 0000 7788 99",
        "bauleistung": False,
        "freistellung": True,
        "po_required": False,
    },
    "Elektro Vogt GmbH": {
        "address": "Ludwigstraße 61, 63067 Offenbach",
        "tax_id": "DE307441920",
        "iban": "DE88 5065 0023 0000 3344 55",
        "bauleistung": False,
        "freistellung": True,
        "po_required": True,
    },
    "Kran Weber GmbH": {
        "address": "Hanauer Landstraße 180, 60314 Frankfurt am Main",
        "tax_id": "DE144820667",
        "iban": "DE27 5005 0000 0000 1122 33",
        "bauleistung": False,
        "freistellung": True,
        "po_required": True,
    },
    "Trockenbau Keller GmbH": {
        "address": "Odenwaldring 5, 64295 Darmstadt",
        "tax_id": "DE399102884",
        "iban": "DE60 5085 0150 0000 6677 88",
        "bauleistung": True,
        "freistellung": True,
        "po_required": True,
    },
    "Malerbetrieb Ritter": {
        "address": "Kaiserstraße 77, 55116 Mainz",
        "tax_id": "DE276330145",
        "iban": "DE13 5505 0120 0000 9900 11",
        "bauleistung": False,
        "freistellung": True,
        "po_required": True,
    },
    "Container Sauer GmbH": {
        "address": "Gewerbepark 3, 65451 Kelsterbach",
        "tax_id": "DE188472055",
        "iban": "DE91 5005 0000 0000 2233 44",
        "bauleistung": False,
        "freistellung": True,
        "po_required": False,
    },
    "Gerüstbau Pfeiffer GmbH": {
        "address": "Mainzer Landstraße 301, 60326 Frankfurt am Main",
        "tax_id": "DE421087336",
        "iban": "DE05 5005 0000 0000 5566 77",
        "bauleistung": True,
        "freistellung": True,
        "po_required": True,
    },
}

# Which VAT rates a supplier may charge is master data, like §13b. A
# construction supplier charges none. Hotel Adler legitimately bills 7% on
# rooms and 19% on parking. Everyone else here charges 19%.
MIXED_RATES = {"Hotel Adler Mainz": ["7", "19"]}
for _name, _info in SUPPLIERS.items():
    _info["allowed_vat_rates"] = ["0"] if _info["bauleistung"] else MIXED_RATES.get(_name, ["19"])

# Every supplier needs a Kreditorenkonto for the DATEV export. In a real
# system these come from the client's chart of accounts.
for _i, (_name, _info) in enumerate(sorted(SUPPLIERS.items()), start=1):
    _info["kreditor"] = str(70000 + _i)

# What we ordered. quantity, unit, agreed unit price.
PURCHASE_ORDERS = {
    "PO-2026-0088": {"supplier": "Schulz Gerüstbau GmbH", "lines": [
        ("Gerüst Stellung", 50, "m²", "42.00"),
        ("Gerüst Vorhaltung", 4, "Wo", "500.00"),
        ("Abbau", 1, "psch", "3900.00"),
    ]},
    "PO-2026-0091": {"supplier": "BauStoff Nord GmbH", "lines": [
        ("Zement CEM II 42,5", 240, "Sack", "18.50"),
        ("Kantholz 10x10", 600, "m", "14.20"),
        ("Dämmplatten WLG 035", 400, "m²", "26.60"),
    ]},
    "PO-2026-0095": {"supplier": "Elektro Vogt GmbH", "lines": [
        ("Kabel NYM-J 5x2,5", 800, "m", "3.45"),
        ("Verteilerschrank", 2, "Stk", "1240.00"),
        ("Kleinmaterial", 1, "psch", "360.00"),
    ]},
    "PO-2026-0097": {"supplier": "Kran Weber GmbH", "lines": [
        ("Autokran 60t", 3, "Tag", "1450.00"),
        ("An- und Abfahrt", 1, "psch", "890.00"),
        ("Bedienung", 24, "Std", "72.00"),
    ]},
    "PO-2026-0099": {"supplier": "Trockenbau Keller GmbH", "lines": [
        ("Trockenbauwände GK 12,5", 320, "m²", "48.50"),
    ]},
    "PO-2026-0101": {"supplier": "Malerbetrieb Ritter", "lines": [
        ("Dispersionsfarbe weiß 15l", 180, "Eimer", "34.50"),
    ]},
    "PO-2026-0103": {"supplier": "Gerüstbau Pfeiffer GmbH", "lines": [
        ("Fassadengerüst", 420, "m²", "11.50"),
        ("Vorhaltung", 6, "Wo", "280.00"),
    ]},
}

# What actually turned up on site.
DELIVERY_NOTES = {
    "LS-7712": {"po": "PO-2026-0091", "date": "2026-12-03", "lines": [
        ("Zement CEM II 42,5", 240, "Sack"),
        ("Kantholz 10x10", 600, "m"),
        ("Dämmplatten WLG 035", 400, "m²"),
    ]},
    "LS-7718": {"po": "PO-2026-0095", "date": "2026-12-05", "lines": [
        ("Kabel NYM-J 5x2,5", 800, "m"),
        ("Verteilerschrank", 2, "Stk"),
        ("Kleinmaterial", 1, "psch"),
    ]},
    "LS-7723": {"po": "PO-2026-0099", "date": "2026-12-08", "lines": [
        ("Trockenbauwände GK 12,5", 320, "m²"),
    ]},
    "LS-7726": {"po": "PO-2026-0101", "date": "2026-12-09", "lines": [
        ("Dispersionsfarbe weiß 15l", 180, "Eimer"),
    ]},
}


# ---------------------------------------------------------------------------
# The twelve invoices
#
# line = (description, quantity, unit, unit_price, vat_rate_percent)
# ---------------------------------------------------------------------------

INVOICES = [
    {
        "id": "INV-001", "stem": "INV-001_schulz_geruestbau", "fmt": "pdf",
        "supplier": "Schulz Gerüstbau GmbH", "number": "R-4471", "date": "2026-12-04",
        "po": "PO-2026-0088", "project": "Logistikzentrum Mainz",
        "lines": [("Gerüst Stellung", 50, "m²", "42.00", 19),
                  ("Gerüst Vorhaltung", 4, "Wo", "500.00", 19),
                  ("Abbau", 1, "psch", "3900.00", 19)],
        "show_vat": True, "reverse_charge_note": False,
        "terms": "Zahlbar innerhalb von 30 Tagen ohne Abzug.",
        "fault": "Umsatzsteuer ausgewiesen, obwohl §13b greift. Keine Freistellungsbescheinigung.",
    },
    {
        "id": "INV-002", "stem": "INV-002_baustoff_nord", "fmt": "zugferd",
        "supplier": "BauStoff Nord GmbH", "number": "2026-11883", "date": "2026-12-05",
        "po": "PO-2026-0091", "delivery_note": "LS-7712", "project": "Logistikzentrum Mainz",
        "lines": [("Zement CEM II 42,5", 240, "Sack", "18.50", 19),
                  ("Kantholz 10x10", 600, "m", "14.20", 19),
                  ("Dämmplatten WLG 035", 400, "m²", "26.60", 19)],
        "show_vat": True, "reverse_charge_note": False,
        "terms": "2% Skonto innerhalb 10 Tagen, 30 Tage netto.",
        "skonto": {"percent": "2.0", "days": 10},
        "fault": None,
    },
    {
        "id": "INV-003", "stem": "INV-003_hartmann_transport", "fmt": "photo",
        "supplier": "Hartmann Transport e.K.", "number": "2026-441", "date": "2026-12-06",
        "po": None, "project": "Logistikzentrum Mainz",
        "lines": [("Abtransport Bauschutt", 6, "Fuhre", "285.00", 19)],
        "show_vat": True, "reverse_charge_note": False,
        "terms": "Zahlbar sofort.",
        "fault": "Foto zu dunkel und schräg aufgenommen. Nicht lesbar.",
    },
    {
        "id": "INV-004", "stem": "INV-004_hotel_adler", "fmt": "pdf",
        "supplier": "Hotel Adler Mainz", "number": "HA-20261204", "date": "2026-12-04",
        "po": None, "project": "Montageteam KW49",
        "lines": [("Übernachtung", 4, "Nacht", "89.00", 7),
                  ("Frühstück", 4, "Pers", "15.00", 19),
                  ("Parkplatz", 4, "Tag", "10.00", 19)],
        "show_vat": True, "reverse_charge_note": False,
        "terms": "Betrag dankend erhalten.",
        "fault": None,
    },
    {
        "id": "INV-005", "stem": "INV-005_aral_tankkarte", "fmt": "pdf",
        "supplier": "Aral Tankkarte", "number": "TK-558120", "date": "2026-12-01",
        "po": None, "project": "Fuhrpark",
        "lines": [("Diesel, Sammelabrechnung November", 1012, "l", "1.528", 19)],
        "show_vat": True, "reverse_charge_note": False,
        "terms": "Lastschrifteinzug 10 Tage nach Rechnungsdatum.",
        "fault": None,
    },
    {
        "id": "INV-006", "stem": "INV-006_elektro_vogt", "fmt": "xrechnung",
        "supplier": "Elektro Vogt GmbH", "number": "EV-2026-0774", "date": "2026-12-07",
        "po": "PO-2026-0095", "delivery_note": "LS-7718", "project": "Logistikzentrum Mainz",
        "lines": [("Kabel NYM-J 5x2,5", 800, "m", "3.45", 19),
                  ("Verteilerschrank", 2, "Stk", "1240.00", 19),
                  ("Kleinmaterial", 1, "psch", "360.00", 19)],
        "show_vat": True, "reverse_charge_note": False,
        "terms": "Zahlbar innerhalb von 14 Tagen ohne Abzug.",
        "fault": None,
    },
    {
        "id": "INV-007", "stem": "INV-007_baustoff_nord_duplikat", "fmt": "pdf",
        "supplier": "BauStoff Nord GmbH", "number": "2026-11883", "date": "2026-12-05",
        "po": "PO-2026-0091", "delivery_note": "LS-7712", "project": "Logistikzentrum Mainz",
        "lines": [("Zement CEM II 42,5", 240, "Sack", "18.50", 19),
                  ("Kantholz 10x10", 600, "m", "14.20", 19),
                  ("Dämmplatten WLG 035", 400, "m²", "26.60", 19)],
        "show_vat": True, "reverse_charge_note": False,
        "terms": "2% Skonto innerhalb 10 Tagen, 30 Tage netto.",
        "fault": "Dieselbe Rechnungsnummer und Summe wie INV-002. Doppelt eingereicht.",
    },
    {
        "id": "INV-008", "stem": "INV-008_kran_weber", "fmt": "pdf",
        "supplier": "Kran Weber GmbH", "number": "KW-2026-312", "date": "2026-12-08",
        "po": "PO-2026-0097", "project": "Logistikzentrum Mainz",
        "lines": [("Autokran 60t", 3, "Tag", "1450.00", 19),
                  ("An- und Abfahrt", 1, "psch", "890.00", 19),
                  ("Bedienung", 24, "Std", "72.00", 19)],
        "show_vat": True, "reverse_charge_note": False,
        "net_override": "6986.00",   # true sum is 6968.00 - digits transposed
        "terms": "Zahlbar innerhalb von 21 Tagen ohne Abzug.",
        "fault": "Nettobetrag stimmt nicht mit den Positionen überein (6.986 statt 6.968).",
    },
    {
        "id": "INV-009", "stem": "INV-009_trockenbau_keller", "fmt": "pdf",
        "supplier": "Trockenbau Keller GmbH", "number": "TK-2026-0455", "date": "2026-12-09",
        "po": "PO-2026-0099", "delivery_note": "LS-7723", "project": "Logistikzentrum Mainz",
        "lines": [("Trockenbauwände GK 12,5", 380, "m²", "48.50", 0)],
        "show_vat": False, "reverse_charge_note": True,
        "terms": "Zahlbar innerhalb von 30 Tagen ohne Abzug.",
        "fault": "380 m² berechnet, 320 m² bestellt und geliefert.",
    },
    {
        "id": "INV-010", "stem": "INV-010_maler_ritter", "fmt": "pdf",
        "supplier": "Malerbetrieb Ritter", "number": "MR-2026-188", "date": "2026-12-09",
        "po": "PO-2026-0101", "delivery_note": "LS-7726", "project": "Logistikzentrum Mainz",
        "lines": [("Dispersionsfarbe weiß 15l", 180, "Eimer", "34.50", 7)],
        "show_vat": True, "reverse_charge_note": False,
        "terms": "Zahlbar innerhalb von 14 Tagen ohne Abzug.",
        "fault": "7% statt 19% Umsatzsteuer auf eine Warenlieferung.",
    },
    {
        "id": "INV-011", "stem": "INV-011_container_sauer", "fmt": "scan",
        "supplier": "Container Sauer GmbH", "number": "CS-2026-9041", "date": "2026-12-02",
        "po": None, "project": "Logistikzentrum Mainz",
        "lines": [("Bürocontainer Miete", 2, "Stk", "185.00", 19),
                  ("Toilettencontainer Miete", 1, "Stk", "140.00", 19),
                  ("Transport", 1, "psch", "320.00", 19)],
        "show_vat": True, "reverse_charge_note": False,
        "terms": "Zahlbar innerhalb von 14 Tagen ohne Abzug.",
        "fault": None,
    },
    {
        "id": "INV-012", "stem": "INV-012_geruestbau_pfeiffer", "fmt": "pdf",
        "supplier": "Gerüstbau Pfeiffer GmbH", "number": "GP-2026-0620", "date": "2026-12-10",
        "po": "PO-2026-0103", "project": "Logistikzentrum Mainz",
        "lines": [("Fassadengerüst", 420, "m²", "11.50", 0),
                  ("Vorhaltung", 6, "Wo", "280.00", 0)],
        "show_vat": False, "reverse_charge_note": True,
        "terms": "Zahlbar innerhalb von 30 Tagen ohne Abzug.",
        "fault": None,
    },
]


# ---------------------------------------------------------------------------
# Totals
# ---------------------------------------------------------------------------

def line_total(line) -> Decimal:
    _, qty, _, price, _ = line
    return money(Decimal(str(qty)) * Decimal(price))


def totals(inv) -> dict:
    """Net, VAT per rate, and gross. Honours a deliberately wrong net."""
    computed_net = sum((line_total(l) for l in inv["lines"]), Decimal("0"))
    stated_net = money(inv["net_override"]) if "net_override" in inv else money(computed_net)

    by_rate: dict[int, Decimal] = {}
    if inv["show_vat"]:
        for l in inv["lines"]:
            rate = l[4]
            by_rate[rate] = by_rate.get(rate, Decimal("0")) + line_total(l)

    vat = Decimal("0")
    vat_rows = []
    for rate in sorted(by_rate):
        base = money(by_rate[rate])
        amount = money(base * Decimal(rate) / Decimal("100"))
        vat += amount
        vat_rows.append((rate, base, amount))

    return {
        "computed_net": money(computed_net),
        "net": stated_net,
        "vat_rows": vat_rows,
        "vat": money(vat),
        "gross": money(stated_net + vat),
    }


# ---------------------------------------------------------------------------
# A digital PDF
# ---------------------------------------------------------------------------

def draw_invoice(path: Path, inv: dict) -> None:
    s = SUPPLIERS[inv["supplier"]]
    t = totals(inv)
    c = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    w, h = A4
    left, right = 22 * mm, w - 22 * mm
    y = h - 28 * mm

    c.setFont("Helvetica-Bold", 12)
    c.drawString(left, y, inv["supplier"])
    y -= 5 * mm
    c.setFont("Helvetica", 8)
    c.drawString(left, y, s["address"])
    y -= 4 * mm
    c.drawString(left, y, f"USt-IdNr. {s['tax_id']}")

    y -= 14 * mm
    c.setFont("Helvetica", 8)
    c.drawString(left, y, BUYER["name"])
    y -= 4 * mm
    c.drawString(left, y, BUYER["address"])

    y -= 14 * mm
    c.setFont("Helvetica-Bold", 15)
    c.drawString(left, y, "Rechnung")

    y -= 8 * mm
    c.setFont("Helvetica", 8.5)
    meta = [f"Rechnungsnummer: {inv['number']}", f"Rechnungsdatum: {inv['date']}"]
    if inv.get("po"):
        meta.append(f"Ihre Bestellung: {inv['po']}")
    if inv.get("delivery_note"):
        meta.append(f"Lieferschein: {inv['delivery_note']}")
    meta.append(f"Bauvorhaben: {inv['project']}")
    for m in meta:
        c.drawString(left, y, m)
        y -= 4.2 * mm

    # line items
    y -= 6 * mm
    cols = [left, left + 78 * mm, left + 96 * mm, left + 112 * mm, left + 142 * mm, right]
    c.setFont("Helvetica-Bold", 7.5)
    c.drawString(cols[0], y, "Position")
    c.drawRightString(cols[2], y, "Menge")
    c.drawString(cols[2] + 2 * mm, y, "Einheit")
    c.drawRightString(cols[4], y, "Einzelpreis")
    c.drawRightString(cols[5], y, "Betrag")
    y -= 2 * mm
    c.setLineWidth(0.4)
    c.line(left, y, right, y)
    y -= 4.5 * mm

    c.setFont("Helvetica", 8)
    for desc, qty, unit, price, rate in inv["lines"]:
        c.drawString(cols[0], y, desc)
        c.drawRightString(cols[2], y, de(money(qty)) if qty % 1 else f"{int(qty):,}".replace(",", "."))
        c.drawString(cols[2] + 2 * mm, y, unit)
        c.drawRightString(cols[4], y, de(money(price)))
        c.drawRightString(cols[5], y, de(line_total((desc, qty, unit, price, rate))))
        if inv["show_vat"]:
            c.setFont("Helvetica", 6.5)
            c.drawRightString(cols[5] + 0, y - 3 * mm, f"{rate}% USt.")
            c.setFont("Helvetica", 8)
            y -= 3 * mm
        y -= 5.2 * mm

    # totals
    y -= 3 * mm
    c.line(left + 100 * mm, y, right, y)
    y -= 5 * mm
    c.setFont("Helvetica", 8.5)
    c.drawString(left + 100 * mm, y, "Nettobetrag")
    c.drawRightString(right, y, f"{de(t['net'])} EUR")
    y -= 5 * mm

    for rate, base, amount in t["vat_rows"]:
        c.drawString(left + 100 * mm, y, f"zzgl. {rate}% USt. auf {de(base)}")
        c.drawRightString(right, y, f"{de(amount)} EUR")
        y -= 5 * mm

    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(left + 100 * mm, y, "Rechnungsbetrag")
    c.drawRightString(right, y, f"{de(t['gross'])} EUR")

    y -= 12 * mm
    c.setFont("Helvetica", 7.5)
    if inv["reverse_charge_note"]:
        c.drawString(left, y, "Steuerschuldnerschaft des Leistungsempfängers (§13b UStG).")
        y -= 4 * mm
    c.drawString(left, y, inv["terms"])
    y -= 4 * mm
    c.drawString(left, y, f"Bankverbindung: {s['iban']}")

    c.setFont("Helvetica", 6)
    c.drawString(left, 14 * mm, "Testbeleg - erfundenes Unternehmen, erfundene Daten.")
    c.showPage()
    c.save()


# ---------------------------------------------------------------------------
# The XML. Real CII element names, reduced content.
# ---------------------------------------------------------------------------

NS = (
    'xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100" '
    'xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100" '
    'xmlns:udt="urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100"'
)


def build_cii(inv: dict) -> str:
    s = SUPPLIERS[inv["supplier"]]
    t = totals(inv)
    date = inv["date"].replace("-", "")

    lines_xml = []
    for i, (desc, qty, unit, price, rate) in enumerate(inv["lines"], start=1):
        lines_xml.append(f"""    <ram:IncludedSupplyChainTradeLineItem>
      <ram:AssociatedDocumentLineDocument><ram:LineID>{i}</ram:LineID></ram:AssociatedDocumentLineDocument>
      <ram:SpecifiedTradeProduct><ram:Name>{desc}</ram:Name></ram:SpecifiedTradeProduct>
      <ram:SpecifiedLineTradeAgreement>
        <ram:NetPriceProductTradePrice><ram:ChargeAmount>{Decimal(price)}</ram:ChargeAmount></ram:NetPriceProductTradePrice>
      </ram:SpecifiedLineTradeAgreement>
      <ram:SpecifiedLineTradeDelivery><ram:BilledQuantity unitCode="{unit}">{qty}</ram:BilledQuantity></ram:SpecifiedLineTradeDelivery>
      <ram:SpecifiedLineTradeSettlement>
        <ram:ApplicableTradeTax>
          <ram:TypeCode>VAT</ram:TypeCode>
          <ram:CategoryCode>{'S' if rate else 'AE'}</ram:CategoryCode>
          <ram:RateApplicablePercent>{rate}</ram:RateApplicablePercent>
        </ram:ApplicableTradeTax>
        <ram:SpecifiedTradeSettlementLineMonetarySummation>
          <ram:LineTotalAmount>{line_total((desc, qty, unit, price, rate))}</ram:LineTotalAmount>
        </ram:SpecifiedTradeSettlementLineMonetarySummation>
      </ram:SpecifiedLineTradeSettlement>
    </ram:IncludedSupplyChainTradeLineItem>""")

    tax_xml = []
    for rate, base, amount in t["vat_rows"]:
        tax_xml.append(f"""      <ram:ApplicableTradeTax>
        <ram:CalculatedAmount>{amount}</ram:CalculatedAmount>
        <ram:TypeCode>VAT</ram:TypeCode>
        <ram:BasisAmount>{base}</ram:BasisAmount>
        <ram:CategoryCode>S</ram:CategoryCode>
        <ram:RateApplicablePercent>{rate}</ram:RateApplicablePercent>
      </ram:ApplicableTradeTax>""")
    if not tax_xml:
        tax_xml.append(f"""      <ram:ApplicableTradeTax>
        <ram:CalculatedAmount>0.00</ram:CalculatedAmount>
        <ram:TypeCode>VAT</ram:TypeCode>
        <ram:BasisAmount>{t['net']}</ram:BasisAmount>
        <ram:CategoryCode>AE</ram:CategoryCode>
        <ram:RateApplicablePercent>0</ram:RateApplicablePercent>
      </ram:ApplicableTradeTax>""")

    po_xml = ""
    if inv.get("po"):
        po_xml = f"""      <ram:BuyerOrderReferencedDocument><ram:IssuerAssignedID>{inv['po']}</ram:IssuerAssignedID></ram:BuyerOrderReferencedDocument>"""

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rsm:CrossIndustryInvoice {NS}>
  <rsm:ExchangedDocumentContext>
    <ram:GuidelineSpecifiedDocumentContextParameter>
      <ram:ID>urn:cen.eu:en16931:2017</ram:ID>
    </ram:GuidelineSpecifiedDocumentContextParameter>
  </rsm:ExchangedDocumentContext>
  <rsm:ExchangedDocument>
    <ram:ID>{inv['number']}</ram:ID>
    <ram:TypeCode>380</ram:TypeCode>
    <ram:IssueDateTime><udt:DateTimeString format="102">{date}</udt:DateTimeString></ram:IssueDateTime>
  </rsm:ExchangedDocument>
  <rsm:SupplyChainTradeTransaction>
{chr(10).join(lines_xml)}
    <ram:ApplicableHeaderTradeAgreement>
      <ram:SellerTradeParty>
        <ram:Name>{inv['supplier']}</ram:Name>
        <ram:SpecifiedTaxRegistration><ram:ID schemeID="VA">{s['tax_id']}</ram:ID></ram:SpecifiedTaxRegistration>
      </ram:SellerTradeParty>
      <ram:BuyerTradeParty>
        <ram:Name>{BUYER['name']}</ram:Name>
        <ram:SpecifiedTaxRegistration><ram:ID schemeID="VA">{BUYER['tax_id']}</ram:ID></ram:SpecifiedTaxRegistration>
      </ram:BuyerTradeParty>
{po_xml}
    </ram:ApplicableHeaderTradeAgreement>
    <ram:ApplicableHeaderTradeDelivery/>
    <ram:ApplicableHeaderTradeSettlement>
      <ram:InvoiceCurrencyCode>EUR</ram:InvoiceCurrencyCode>
{chr(10).join(tax_xml)}
      <ram:SpecifiedTradePaymentTerms><ram:Description>{inv['terms']}</ram:Description></ram:SpecifiedTradePaymentTerms>
      <ram:SpecifiedTradeSettlementHeaderMonetarySummation>
        <ram:LineTotalAmount>{t['computed_net']}</ram:LineTotalAmount>
        <ram:TaxBasisTotalAmount>{t['net']}</ram:TaxBasisTotalAmount>
        <ram:TaxTotalAmount currencyID="EUR">{t['vat']}</ram:TaxTotalAmount>
        <ram:GrandTotalAmount>{t['gross']}</ram:GrandTotalAmount>
        <ram:DuePayableAmount>{t['gross']}</ram:DuePayableAmount>
      </ram:SpecifiedTradeSettlementHeaderMonetarySummation>
    </ram:ApplicableHeaderTradeSettlement>
  </rsm:SupplyChainTradeTransaction>
</rsm:CrossIndustryInvoice>
"""


def make_zugferd(path: Path, inv: dict) -> None:
    """A PDF a person can read, with the invoice XML attached inside it."""
    draw_invoice(path, inv)
    xml = build_cii(inv).encode("utf-8")
    with pikepdf.open(str(path), allow_overwriting_input=True) as pdf:
        pdf.attachments["factur-x.xml"] = pikepdf.AttachedFileSpec(
            pdf, xml, mime_type="text/xml",
            description="Factur-X/ZUGFeRD invoice",
        )
        pdf.save(str(path))


# ---------------------------------------------------------------------------
# Images: a readable scan, and a photo that is not
# ---------------------------------------------------------------------------

def invoice_text_image(inv: dict, width=1240, height=1754) -> Image.Image:
    s = SUPPLIERS[inv["supplier"]]
    t = totals(inv)
    img = Image.new("RGB", (width, height), (252, 252, 250))
    d = ImageDraw.Draw(img)
    f_b = ImageFont.truetype(FONT_BOLD, 30)
    f_r = ImageFont.truetype(FONT_REG, 21)
    f_s = ImageFont.truetype(FONT_REG, 18)
    f_m = ImageFont.truetype(FONT_MONO, 20)

    x, y = 90, 90
    d.text((x, y), inv["supplier"], font=f_b, fill=(20, 20, 18)); y += 44
    d.text((x, y), s["address"], font=f_s, fill=(70, 70, 65)); y += 28
    d.text((x, y), f"USt-IdNr. {s['tax_id']}", font=f_s, fill=(70, 70, 65)); y += 70

    d.text((x, y), BUYER["name"], font=f_r, fill=(30, 30, 28)); y += 28
    d.text((x, y), BUYER["address"], font=f_s, fill=(70, 70, 65)); y += 70

    d.text((x, y), "Rechnung", font=f_b, fill=(20, 20, 18)); y += 50
    d.text((x, y), f"Rechnungsnummer: {inv['number']}", font=f_m, fill=(40, 40, 38)); y += 30
    d.text((x, y), f"Rechnungsdatum: {inv['date']}", font=f_m, fill=(40, 40, 38)); y += 30
    d.text((x, y), f"Bauvorhaben: {inv['project']}", font=f_m, fill=(40, 40, 38)); y += 60

    d.line((x, y, width - 90, y), fill=(160, 160, 155), width=2); y += 20
    for desc, qty, unit, price, rate in inv["lines"]:
        d.text((x, y), desc, font=f_r, fill=(25, 25, 23))
        d.text((x + 660, y), f"{qty} {unit}", font=f_m, fill=(25, 25, 23))
        d.text((x + 830, y), de(money(price)), font=f_m, fill=(25, 25, 23))
        d.text((x + 960, y), de(line_total((desc, qty, unit, price, rate))), font=f_m, fill=(25, 25, 23))
        y += 36
    y += 16
    d.line((x + 600, y, width - 90, y), fill=(160, 160, 155), width=2); y += 22

    d.text((x + 600, y), "Nettobetrag", font=f_r, fill=(25, 25, 23))
    d.text((x + 960, y), de(t["net"]), font=f_m, fill=(25, 25, 23)); y += 34
    for rate, base, amount in t["vat_rows"]:
        d.text((x + 600, y), f"zzgl. {rate}% USt.", font=f_r, fill=(25, 25, 23))
        d.text((x + 960, y), de(amount), font=f_m, fill=(25, 25, 23)); y += 34
    d.text((x + 600, y), "Rechnungsbetrag", font=ImageFont.truetype(FONT_BOLD, 22), fill=(20, 20, 18))
    d.text((x + 960, y), de(t["gross"]), font=ImageFont.truetype(FONT_MONO, 22), fill=(20, 20, 18)); y += 60

    d.text((x, y), inv["terms"], font=f_s, fill=(70, 70, 65)); y += 26
    d.text((x, y), f"Bankverbindung: {s['iban']}", font=f_s, fill=(70, 70, 65))
    d.text((x, height - 70), "Testbeleg - erfundenes Unternehmen, erfundene Daten.",
           font=ImageFont.truetype(FONT_REG, 15), fill=(130, 130, 125))
    return img


def make_scan(path: Path, inv: dict) -> None:
    """An image-only PDF. Readable, but only through OCR."""
    img = invoice_text_image(inv)
    img = img.rotate(0.35, expand=False, fillcolor=(252, 252, 250))
    px = img.load()
    rnd = random.Random(11)
    for _ in range(14000):                      # light scanner speckle
        xx, yy = rnd.randrange(img.width), rnd.randrange(img.height)
        v = rnd.randint(205, 240)
        px[xx, yy] = (v, v, v - 3)
    img.convert("RGB").save(str(path), "PDF", resolution=150.0)


def make_photo(path: Path, inv: dict) -> None:
    """A phone photograph taken badly. Deliberately below any OCR threshold."""
    img = invoice_text_image(inv).convert("RGB")
    img = img.rotate(-7.5, expand=True, fillcolor=(18, 17, 15))

    # under-exposed
    img = Image.eval(img, lambda v: int(v * 0.30))

    # a hand shadow across the page
    shadow = Image.new("L", img.size, 0)
    sd = ImageDraw.Draw(shadow)
    w, h = img.size
    sd.polygon([(0, int(h * 0.18)), (w, int(h * 0.02)), (w, int(h * 0.62)), (0, int(h * 0.80))], fill=150)
    shadow = shadow.filter(ImageFilter.GaussianBlur(70))
    img = Image.composite(Image.eval(img, lambda v: int(v * 0.45)), img, shadow)

    img = img.filter(ImageFilter.GaussianBlur(2.4))

    # sensor noise
    px = img.load()
    rnd = random.Random(7)
    for _ in range(90000):
        xx, yy = rnd.randrange(img.width), rnd.randrange(img.height)
        r, g, b = px[xx, yy]
        n = rnd.randint(-22, 22)
        px[xx, yy] = (max(0, min(255, r + n)), max(0, min(255, g + n)), max(0, min(255, b + n)))

    img.resize((img.width // 2, img.height // 2)).save(str(path), "JPEG", quality=58)


# ---------------------------------------------------------------------------
# Expected answers
# ---------------------------------------------------------------------------

def expected_for(inv: dict) -> dict:
    s = SUPPLIERS[inv["supplier"]]
    t = totals(inv)
    findings: list[str] = []

    if inv["fmt"] == "photo":
        return {
            "id": inv["id"], "status": "PRUEFUNG_NOETIG",
            "findings": ["document_unreadable"],
            "fields": {}, "note": inv["fault"],
        }

    # arithmetic
    if t["net"] != t["computed_net"]:
        findings.append("totals_mismatch")

    # §13b: construction work must be invoiced without VAT, with the note
    if s["bauleistung"]:
        if inv["show_vat"]:
            findings.append("reverse_charge_missing")
        if not s["freistellung"]:
            findings.append("withholding_tax_due")
    else:
        # goods and non-construction services: check the rate on each line
        for desc, qty, unit, price, rate in inv["lines"]:
            reduced_ok = desc.startswith("Übernachtung")
            if rate == 7 and not reduced_ok:
                findings.append("vat_rate_wrong")
                break

    # against the order
    po = PURCHASE_ORDERS.get(inv.get("po") or "")
    if po:
        ordered = {d: q for d, q, _u, _p in po["lines"]}
        for desc, qty, unit, price, rate in inv["lines"]:
            if desc in ordered and qty > ordered[desc]:
                findings.append("quantity_over_order")
                break
    elif s["po_required"]:
        findings.append("no_purchase_order")

    # duplicates: INV-007 repeats INV-002
    if inv["id"] == "INV-007":
        findings.append("duplicate_invoice")

    if inv.get("skonto"):
        findings.append("skonto_deadline")

    hard = {"totals_mismatch", "reverse_charge_missing", "vat_rate_wrong",
            "quantity_over_order", "duplicate_invoice"}
    soft = {"withholding_tax_due", "no_purchase_order", "skonto_deadline"}

    if any(f in hard for f in findings):
        status = "FEHLER"
    elif any(f in soft for f in findings):
        status = "GEPRUEFT_MIT_HINWEIS"
    else:
        status = "GEPRUEFT"

    return {
        "id": inv["id"],
        "status": status,
        "findings": sorted(set(findings)),
        "fields": {
            "supplier": inv["supplier"],
            "invoice_number": inv["number"],
            "invoice_date": inv["date"],
            "purchase_order": inv.get("po"),
            "net": str(t["net"]),
            "vat": str(t["vat"]),
            "gross": str(t["gross"]),
            "line_count": len(inv["lines"]),
        },
        "note": inv["fault"],
    }


# ---------------------------------------------------------------------------

def main() -> None:
    INVOICE_DIR.mkdir(parents=True, exist_ok=True)
    MASTER_DIR.mkdir(parents=True, exist_ok=True)

    index, expected = [], []

    for inv in INVOICES:
        fmt = inv["fmt"]
        if fmt == "pdf":
            name = inv["stem"] + ".pdf"
            draw_invoice(INVOICE_DIR / name, inv)
        elif fmt == "zugferd":
            name = inv["stem"] + "_zugferd.pdf"
            make_zugferd(INVOICE_DIR / name, inv)
        elif fmt == "xrechnung":
            name = inv["stem"] + "_xrechnung.xml"
            (INVOICE_DIR / name).write_text(build_cii(inv), encoding="utf-8")
        elif fmt == "scan":
            name = inv["stem"] + "_scan.pdf"
            make_scan(INVOICE_DIR / name, inv)
        elif fmt == "photo":
            name = "IMG_8841.jpg"          # applicants do not name files helpfully
            make_photo(INVOICE_DIR / name, inv)
        else:
            raise ValueError(fmt)

        t = totals(inv)
        index.append({
            "id": inv["id"], "file": name, "format": fmt,
            "supplier": inv["supplier"], "number": inv["number"],
            "gross": str(t["gross"]), "fault": inv["fault"],
        })
        expected.append(expected_for(inv))
        print(f"  {inv['id']}  {fmt:<10} {name}")

    (MASTER_DIR / "suppliers.json").write_text(
        json.dumps(SUPPLIERS, indent=2, ensure_ascii=False), encoding="utf-8")
    (MASTER_DIR / "purchase_orders.json").write_text(
        json.dumps(PURCHASE_ORDERS, indent=2, ensure_ascii=False), encoding="utf-8")
    (MASTER_DIR / "delivery_notes.json").write_text(
        json.dumps(DELIVERY_NOTES, indent=2, ensure_ascii=False), encoding="utf-8")
    (OUT / "index.json").write_text(
        json.dumps(index, indent=2, ensure_ascii=False), encoding="utf-8")
    (OUT / "expected.json").write_text(
        json.dumps(expected, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"\n{len(index)} invoices written to {INVOICE_DIR}")
    print(f"Master data in {MASTER_DIR}")
    print("Expected answers in expected.json")


if __name__ == "__main__":
    main()
