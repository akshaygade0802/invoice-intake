"""Read an invoice file into an Invoice.

Cheapest reader first. XML carries the figures as data, so nothing has to be
found, guessed or parsed out of a sentence. Only when there is no XML do we
fall back to reading text, and only then to reading pixels.
"""

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree

import pikepdf

from rules import Invoice, Line

import re

import pdfplumber

NS = {
    "rsm": "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100",
    "ram": "urn:un:unece:uncefact:data:standard:"
           "ReusableAggregateBusinessInformationEntity:100",
    "udt": "urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100",
}

# Names a ZUGFeRD or Factur-X PDF may give its embedded invoice.
XML_ATTACHMENTS = (
    "factur-x.xml",
    "zugferd-invoice.xml",
    "xrechnung.xml",
    "ZUGFeRD-invoice.xml",
)


class NoXmlFound(Exception):
    """The file carries no e-invoice XML. Try the next reader."""


def xml_bytes(path) -> bytes:
    """Get the invoice XML, whether it is the file itself or inside a PDF."""
    path = Path(path)

    if path.suffix.lower() == ".xml":
        return path.read_bytes()

    if path.suffix.lower() == ".pdf":
        with pikepdf.open(str(path)) as pdf:
            for name in XML_ATTACHMENTS:
                if name in pdf.attachments:
                    return bytes(pdf.attachments[name].get_file().read_bytes())

    raise NoXmlFound(path.name)


def _text(node, path, default=None):
    found = node.find(path, NS)
    if found is None or found.text is None:
        return default
    return found.text.strip()


def read_xml(path) -> Invoice:
    root = ElementTree.fromstring(xml_bytes(path))

    lines = []
    for item in root.findall(".//ram:IncludedSupplyChainTradeLineItem", NS):
        quantity = item.find(".//ram:BilledQuantity", NS)
        lines.append(
            Line(
                description=_text(item, ".//ram:SpecifiedTradeProduct/ram:Name", ""),
                quantity=Decimal(quantity.text.strip()),
                unit=quantity.get("unitCode", ""),
                unit_price=Decimal(
                    _text(item, ".//ram:NetPriceProductTradePrice/ram:ChargeAmount", "0")
                ),
                vat_rate=Decimal(
                    _text(item, ".//ram:ApplicableTradeTax/ram:RateApplicablePercent", "0")
                ),
            )
        )

    settlement = root.find(".//ram:ApplicableHeaderTradeSettlement", NS)
    totals = settlement.find(
        "ram:SpecifiedTradeSettlementHeaderMonetarySummation", NS
    )

    # EN 16931 category code AE means "VAT reverse charge". A §13b invoice
    # carries it as data, so the note never has to be found in the text.
    category = _text(settlement, "ram:ApplicableTradeTax/ram:CategoryCode", "")

    issued = _text(root, ".//ram:IssueDateTime/udt:DateTimeString")

    return Invoice(
        supplier_name=_text(root, ".//ram:SellerTradeParty/ram:Name", ""),
        invoice_number=_text(root, ".//rsm:ExchangedDocument/ram:ID", ""),
        invoice_date=datetime.strptime(issued, "%Y%m%d").date(),
        purchase_order=_text(
            root, ".//ram:BuyerOrderReferencedDocument/ram:IssuerAssignedID"
        ),
        lines=lines,
        stated_net=Decimal(_text(totals, "ram:TaxBasisTotalAmount", "0")),
        stated_vat=Decimal(_text(totals, "ram:TaxTotalAmount", "0")),
        stated_gross=Decimal(_text(totals, "ram:GrandTotalAmount", "0")),
        reverse_charge_note=(category == "AE"),
    )



MIN_CHARS_DIGITAL = 40

# Every pattern below is fitted to one invoice layout. See the warning at the
# bottom of this file.
ITEM = re.compile(
    r"^(?P<description>.+?)\s+(?P<quantity>\d[\d.]*(?:,\d+)?)\s+(?P<unit>\S+)\s+"
    r"(?P<price>\d[\d.]*,\d{2})\s+(?P<amount>\d[\d.]*,\d{2})$"
)
VAT_ON_LINE = re.compile(r"^(\d+)% USt\.$")
NET_TOTAL = re.compile(r"Nettobetrag\s+(\d[\d.]*,\d{2})\s+EUR")
GROSS_TOTAL = re.compile(r"Rechnungsbetrag\s+(\d[\d.]*,\d{2})\s+EUR")
VAT_TOTAL = re.compile(r"zzgl\.\s+\d+% USt\. auf \d[\d.]*,\d{2}\s+(\d[\d.]*,\d{2})\s+EUR")
INVOICE_NUMBER = re.compile(r"Rechnungsnummer:\s*(\S+)")
INVOICE_DATE = re.compile(r"Rechnungsdatum:\s*(\d{4}-\d{2}-\d{2})")
ORDER_NUMBER = re.compile(r"Ihre Bestellung:\s*(\S+)")

REVERSE_CHARGE_PHRASE = "Steuerschuldnerschaft des Leistungsempfängers"


class NotEnoughText(Exception):
    """Too little text to work with. The next reader is OCR."""


def german_number(value: str) -> Decimal:
    """1.234,56 -> Decimal('1234.56'). The dot groups, the comma decides."""
    return Decimal(value.replace(".", "").replace(",", "."))


def pdf_text(path) -> str:
    with pdfplumber.open(str(path)) as pdf:
        text = "\n".join(page.extract_text() or "" for page in pdf.pages)

    if len(text.strip()) < MIN_CHARS_DIGITAL:
        raise NotEnoughText(str(path))

    return text


def _one(pattern, text, default=None):
    found = pattern.search(text)
    return default if found is None else found.group(1)


def read_pdf(path) -> Invoice:
    text = pdf_text(path)
    rows = [row.strip() for row in text.splitlines() if row.strip()]

    lines = []
    in_table = False

    for position, row in enumerate(rows):
        if row.startswith("Position Menge"):
            in_table = True
            continue
        if not in_table:
            continue
        if row.startswith("Nettobetrag"):
            break

        item = ITEM.match(row)
        if item is None:
            continue

        # The rate sits on its own line under the item. A §13b invoice has
        # no such line at all, and that is not an error — it is zero.
        rate = Decimal("0")
        if position + 1 < len(rows):
            on_next = VAT_ON_LINE.match(rows[position + 1])
            if on_next:
                rate = Decimal(on_next.group(1))

        lines.append(
            Line(
                description=item["description"],
                quantity=german_number(item["quantity"]),
                unit=item["unit"],
                unit_price=german_number(item["price"]),
                vat_rate=rate,
            )
        )

    # One invoice can carry several rates, each on its own line. Add them up.
    vat = sum((german_number(v) for v in VAT_TOTAL.findall(text)), Decimal("0.00"))

    return Invoice(
        supplier_name=rows[0],
        invoice_number=_one(INVOICE_NUMBER, text, ""),
        invoice_date=datetime.strptime(_one(INVOICE_DATE, text), "%Y-%m-%d").date(),
        purchase_order=_one(ORDER_NUMBER, text),
        lines=lines,
        stated_net=german_number(_one(NET_TOTAL, text, "0,00")),
        stated_vat=vat,
        stated_gross=german_number(_one(GROSS_TOTAL, text, "0,00")),
        reverse_charge_note=REVERSE_CHARGE_PHRASE in text,
    )