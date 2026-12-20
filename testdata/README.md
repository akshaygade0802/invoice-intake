# Test set

Twelve German construction invoices. Every fault is in there on purpose, so the
correct answer exists before any code reads a file.

If the checker disagrees with `expected.json`, the checker is wrong.

Rebuild everything with:

```bash
python3 generate.py
```

The content is reproducible: every run produces the same invoices, with the
same text, figures and XML. The bytes are not. The PDFs carry creation
timestamps, so the files differ from run to run. reportlab is called with
`invariant=1`, which stops it from writing a timestamp, but the ZUGFeRD file
(INV-002) is still stamped by pikepdf when the XML is attached, so it varies
even with `invariant=1`.

## What is here

```
invoices/     the twelve documents
master/       suppliers, purchase orders, delivery notes
index.json    one line per invoice: id, file, format, the fault
expected.json the answers: status, finding codes, field values
generate.py   builds all of it
```

## The twelve

| id | format | supplier | what is wrong |
|---|---|---|---|
| INV-001 | PDF | Schulz Gerüstbau | 19% VAT charged on a Bauleistung. §13b reverse charge missing, and no exemption certificate on file |
| INV-002 | **ZUGFeRD** | BauStoff Nord | nothing. Skonto 2% / 10 days is running |
| INV-003 | **photo** | Hartmann Transport | unreadable. Dark, skewed, blurred |
| INV-004 | PDF | Hotel Adler | nothing. 7% and 19% on the same invoice |
| INV-005 | PDF | Aral Tankkarte | nothing. Fuel, so no purchase order exists |
| INV-006 | **XRechnung** | Elektro Vogt | nothing. Pure XML, no PDF at all |
| INV-007 | PDF | BauStoff Nord | duplicate of INV-002. Same number, same amount |
| INV-008 | PDF | Kran Weber | stated net 6.986,00, line items sum to 6.968,00 |
| INV-009 | PDF | Trockenbau Keller | 380 m² billed, 320 m² ordered and delivered |
| INV-010 | PDF | Malerbetrieb Ritter | 7% VAT on a goods delivery that should be 19% |
| INV-011 | **scan** | Container Sauer | nothing. Image-only PDF, needs OCR |
| INV-012 | PDF | Gerüstbau Pfeiffer | nothing. §13b correctly applied. The control case |

Six clean, six faulty. The clean ones matter as much: a checker that flags
everything is as useless as one that flags nothing.

## Which reading path each one exercises

| path | invoices | what it proves |
|---|---|---|
| XML, direct | INV-002, INV-006 | no model, no OCR, exact figures |
| pdfplumber | eight PDFs | text is clean, meaning is not |
| OCR, readable | INV-011 | 92% confidence, 562 characters |
| OCR, unreadable | INV-003 | 0 characters, 0% confidence. Stop and say so |

INV-012 is worth keeping. INV-001 and INV-012 are both scaffolding invoices:
one charges VAT when it must not, the other is correct. A checker that only
ever sees the broken one can pass by always complaining.

## Finding codes

| code | means |
|---|---|
| `totals_mismatch` | the line items do not add up to the stated net |
| `vat_rate_wrong` | wrong rate on a line |
| `reverse_charge_missing` | VAT charged where §13b puts it on the recipient |
| `withholding_tax_due` | construction payment, no Freistellungsbescheinigung on file |
| `quantity_over_order` | billed more than was ordered |
| `no_purchase_order` | an order was expected and there is none |
| `duplicate_invoice` | this number and amount have been seen before |
| `skonto_deadline` | an early payment discount is running out |
| `document_unreadable` | could not be read. No fields taken, nothing judged |

Statuses: `GEPRUEFT`, `GEPRUEFT_MIT_HINWEIS`, `FEHLER`, `PRUEFUNG_NOETIG`.

## Honest limits

**The XML is reduced.** It uses the real CII element names and namespaces, so
the paths you write will work against real files, but a real XRechnung carries
far more than this. The ZUGFeRD PDFs carry the XML as a `factur-x.xml`
attachment, which is where a real one puts it, but they are not PDF/A-3 and
would not pass a conformance validator.

**§13b is set in master data, not inferred.** `suppliers.json` says which
suppliers do construction work. Nothing here tries to work that out from the
line text, because that judgement belongs to a human and a tax adviser.

**Twelve invoices is a small sample.** Nothing measured against this set is a
statistic. It is enough to catch the obvious mistakes and no more.

**Everything is invented.** Companies, addresses, tax numbers, IBANs, amounts.
Any resemblance to a real firm is accidental.
