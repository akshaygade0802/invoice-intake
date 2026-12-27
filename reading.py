"""Read an invoice file into an Invoice.

Three readers, cheapest first:

    XML          XRechnung and ZUGFeRD. The figures arrive as data.
    pdfplumber   digital PDFs. Clean text, but the layout has to be known.
    OCR          scans and photos. Pixels, and a confidence score.

Each hands over to the next when it cannot do the job. When none of them can,
read_invoice raises Unreadable, and that is an answer: a person has to look.
"""

import re
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree

import pdfplumber
import pikepdf
import pytesseract
from pdf2image import convert_from_path
from PIL import Image

from rules import Invoice, Line
from dataclasses import replace

# ---------------------------------------------------------------- settings

MIN_CHARS_DIGITAL = 40      # below this, a PDF has no usable text layer
MIN_OCR_CONFIDENCE = 55.0   # below this, we did not read the page
OCR_DPI = 200
OCR_LANGUAGE = "deu"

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

# Every pattern below is fitted to the layouts in testdata/. See the README:
# they are a fast path for known layouts, not a general invoice reader.
ITEM = re.compile(
    r"^(?P<description>.+?)\s+(?P<quantity>\d[\d.]*(?:,\d+)?)\s+(?P<unit>\S+)\s+"
    r"(?P<price>\d[\d.]*,\d{2})\s+(?P<amount>\d[\d.]*,\d{2})$"
)
VAT_ON_LINE = re.compile(r"^(\d+)% USt\.$")
NET_TOTAL = re.compile(r"Nettobetrag\s+(\d[\d.]*,\d{2})")
GROSS_TOTAL = re.compile(r"Rechnungsbetrag\s+(\d[\d.]*,\d{2})")
VAT_TOTAL = re.compile(r"zzgl\.\s+\d+% USt\.(?:\s+auf\s+\d[\d.]*,\d{2})?\s+(\d[\d.]*,\d{2})")
VAT_RATE_IN_TOTAL = re.compile(r"zzgl\.\s+(\d+)% USt\.")
INVOICE_NUMBER = re.compile(r"Rechnungsnummer:\s*(\S+)")
INVOICE_DATE = re.compile(r"Rechnungsdatum:\s*(\d{4}-\d{2}-\d{2})")
ORDER_NUMBER = re.compile(r"Ihre Bestellung:\s*(\S+)")

REVERSE_CHARGE_PHRASE = "Steuerschuldnerschaft des Leistungsempfängers"


class NoXmlFound(Exception):
    """No e-invoice XML in this file. Try the next reader."""


class NotEnoughText(Exception):
    """Too little text to work with. The next reader is OCR."""


class Unreadable(Exception):
    """Could not read it. Take no fields, judge nothing, give it to a person."""

    def __init__(self, filename, confidence, characters):
        self.filename = filename
        self.confidence = confidence
        self.characters = characters
        super().__init__(
            f"{filename}: OCR confidence {confidence:.0f}%, {characters} characters"
        )


def german_number(value: str) -> Decimal:
    """1.234,56 -> Decimal('1234.56'). The dot groups, the comma decides."""
    return Decimal(value.replace(".", "").replace(",", "."))


def _one(pattern, text, default=None):
    found = pattern.search(text)
    return default if found is None else found.group(1)


# -------------------------------------------------------------- 1. the XML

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


def _xml_text(node, path, default=None):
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
                description=_xml_text(item, ".//ram:SpecifiedTradeProduct/ram:Name", ""),
                quantity=Decimal(quantity.text.strip()),
                unit=quantity.get("unitCode", ""),
                unit_price=Decimal(
                    _xml_text(item, ".//ram:NetPriceProductTradePrice/ram:ChargeAmount", "0")
                ),
                vat_rate=Decimal(
                    _xml_text(item, ".//ram:ApplicableTradeTax/ram:RateApplicablePercent", "0")
                ),
                stated_amount=Decimal(
                    _xml_text(item, ".//ram:LineTotalAmount", "0")
                ),
            )
        )

    settlement = root.find(".//ram:ApplicableHeaderTradeSettlement", NS)
    totals = settlement.find("ram:SpecifiedTradeSettlementHeaderMonetarySummation", NS)

    # EN 16931 category code AE means "VAT reverse charge". A §13b invoice
    # carries it as data, so the note never has to be found in the text.
    category = _xml_text(settlement, "ram:ApplicableTradeTax/ram:CategoryCode", "")

    issued = _xml_text(root, ".//ram:IssueDateTime/udt:DateTimeString")

    return Invoice(
        supplier_name=_xml_text(root, ".//ram:SellerTradeParty/ram:Name", ""),
        invoice_number=_xml_text(root, ".//rsm:ExchangedDocument/ram:ID", ""),
        invoice_date=datetime.strptime(issued, "%Y%m%d").date(),
        purchase_order=_xml_text(
            root, ".//ram:BuyerOrderReferencedDocument/ram:IssuerAssignedID"
        ),
        lines=lines,
        stated_net=Decimal(_xml_text(totals, "ram:TaxBasisTotalAmount", "0")),
        stated_vat=Decimal(_xml_text(totals, "ram:TaxTotalAmount", "0")),
        stated_gross=Decimal(_xml_text(totals, "ram:GrandTotalAmount", "0")),
        reverse_charge_note=(category == "AE"),
        payment_terms=_xml_text(
            settlement, "ram:SpecifiedTradePaymentTerms/ram:Description", ""
        ),
    )


# ------------------------------------------------------- 2. text, any source

def _invoice_from_text(text: str) -> Invoice:
    """Turn invoice text into an Invoice, however the text was obtained."""
    rows = [row.strip() for row in text.splitlines() if row.strip()]

    lines = []
    for position, row in enumerate(rows):
        if row.startswith("Nettobetrag"):
            break

        item = ITEM.match(row)
        if item is None:
            continue

        # The rate sits on its own line under the item. A §13b invoice has no
        # such line at all, and that is not an error -- it is zero.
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
                stated_amount=german_number(item["amount"]),
            )
        )

    # Some layouts print the rate only once, in the totals, instead of under
    # every line. If no line carried a rate and exactly one rate appears in
    # the totals, it applies to all of them.
    rates_in_total = set(VAT_RATE_IN_TOTAL.findall(text))
    if lines and all(line.vat_rate == 0 for line in lines) and len(rates_in_total) == 1:
        only = Decimal(rates_in_total.pop())
        lines = [replace(line, vat_rate=only) for line in lines]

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


# ------------------------------------------------------- 3. the digital PDF

def pdf_text(path) -> str:
    with pdfplumber.open(str(path)) as pdf:
        text = "\n".join(page.extract_text() or "" for page in pdf.pages)

    if len(text.strip()) < MIN_CHARS_DIGITAL:
        raise NotEnoughText(str(path))

    return text


def read_pdf(path) -> Invoice:
    return _invoice_from_text(pdf_text(path))


# -------------------------------------------------------------- 4. the OCR

def page_images(path):
    path = Path(path)
    if path.suffix.lower() == ".pdf":
        return convert_from_path(str(path), dpi=OCR_DPI)
    return [Image.open(str(path))]


def ocr_page(image):
    """Return the page's text and the mean confidence of its words."""
    data = pytesseract.image_to_data(
        image, lang=OCR_LANGUAGE, output_type=pytesseract.Output.DICT
    )
    scores = [
        int(c)
        for word, c in zip(data["text"], data["conf"])
        if word.strip() and int(c) >= 0
    ]
    confidence = sum(scores) / len(scores) if scores else 0.0
    return pytesseract.image_to_string(image, lang=OCR_LANGUAGE), confidence


def ocr_text(path) -> str:
    """OCR every page. The WORST page decides, not the average.

    Averaging across pages lets one unreadable page hide behind three good
    ones, and the fields you need may be on exactly that page.
    """
    texts, worst = [], 100.0

    for image in page_images(path):
        text, confidence = ocr_page(image)
        worst = min(worst, confidence)
        texts.append(text)

    joined = "\n".join(texts)

    if worst < MIN_OCR_CONFIDENCE or len(joined.strip()) < MIN_CHARS_DIGITAL:
        raise Unreadable(Path(path).name, worst, len(joined.strip()))

    return joined


def read_ocr(path) -> Invoice:
    return _invoice_from_text(ocr_text(path))


# --------------------------------------------------------------- the chain

def read_invoice(path) -> Invoice:
    """Try each reader, cheapest first.

    Raises Unreadable when none of them can do it. That is an answer, not a
    failure: it means a person has to look at the document.
    """
    path = Path(path)

    try:
        return read_xml(path)
    except NoXmlFound:
        pass

    # Only a PDF can carry a text layer. A photo goes straight to OCR.
    if path.suffix.lower() == ".pdf":
        try:
            return read_pdf(path)
        except NotEnoughText:
            pass

    return read_ocr(path)