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