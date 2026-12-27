# invoice-intake

Checks German construction invoices before they are paid, and writes the
approved ones into the accounting system.

Reads an invoice — XRechnung, ZUGFeRD, a digital PDF, a scan or a photo —
pulls out the fields, runs nine checks against supplier master data, purchase
orders and delivery notes, and exports what passes as a DATEV Buchungsstapel.

Built against a test set of twelve invoices with known faults, in
[`testdata/`](testdata/README.md). The correct answer for every one of them
exists in `expected.json` before any code reads a file.

## Try it

```bash
python run.py testdata/invoices 2026-12-08 --model --export EXTF_Buchungsstapel.csv
```


```
12 documents in testdata/invoices

  FAIL  INV-001   FEHLER                reverse_charge_missing, withholding_tax_due
  hint  INV-002   GEPRUEFT_MIT_HINWEIS  skonto_deadline
  ?     INV-003   PRUEFUNG_NOETIG       document_unreadable
  ok    INV-004   GEPRUEFT              -
  ok    INV-005   GEPRUEFT              -
  ok    INV-006   GEPRUEFT              -
  FAIL  INV-007   FEHLER                duplicate_invoice
  FAIL  INV-008   FEHLER                totals_mismatch
  FAIL  INV-009   FEHLER                quantity_over_order
  FAIL  INV-010   FEHLER                vat_rate_wrong
  ok    INV-011   GEPRUEFT              -
  ok    INV-012   GEPRUEFT              -

    5  GEPRUEFT
    1  GEPRUEFT_MIT_HINWEIS
    5  FEHLER
    1  PRUEFUNG_NOETIG

  6 of 12 need a person.
  7 bookings written to EXTF_Buchungsstapel.csv; 6 held back.
```


`--model` lets the local model read free-text payment terms; without it
everything else still runs and only the Skonto is missed. `--export` writes
the DATEV batch.

For one document, with its fields, lines and findings:

```bash
python run.py testdata/invoices/INV-001_schulz_geruestbau.pdf 2026-12-08
```

## The design, in one line

**The model reads. Python decides.**

No model touches arithmetic, VAT, matching or the verdict. Those are rules,
and rules can be tested. The model's only job is to find values in messy
input, and everything it returns is range-checked before it is used.

## What is checked

| Code | Means |
|---|---|
| `totals_mismatch` | the line items do not add up to the stated net |
| `vat_rate_wrong` | a rate this supplier may not charge |
| `reverse_charge_missing` | VAT charged where §13b UStG puts it on the recipient |
| `withholding_tax_due` | construction work, no Freistellungsbescheinigung on file (§48 EStG) |
| `quantity_over_order` | billed more than was ordered, or more than arrived |
| `price_over_order` | billed above the unit price agreed on the order |
| `no_purchase_order` | an order was required and the invoice names none |
| `duplicate_invoice` | this supplier has already sent this invoice number |
| `skonto_deadline` | an early-payment discount is still worth taking |
| `document_unreadable` | could not be read. No fields taken, nothing judged |

Statuses: `GEPRUEFT`, `GEPRUEFT_MIT_HINWEIS`, `FEHLER`, `PRUEFUNG_NOETIG`.

An unreadable document outranks everything. If it could not be read, the
system has no business saying whether it is correct.

## How reading works

Three readers, cheapest first. Each hands over to the next when it cannot do
the job.

| Reader | Used for | What it costs |
|---|---|---|
| XML | XRechnung, ZUGFeRD | nothing. The figures arrive as data |
| pdfplumber + patterns | digital PDFs in a known layout | nothing |
| OCR | scans and photos | a second or two, and a confidence score |
| local model | free text, and layouts the patterns miss | a few seconds per invoice |

OCR confidence is the mean across a page's words, and **the worst page
decides.** Averaging across pages would let one unreadable page hide behind
three good ones, and the fields you need may be on exactly that page.

### What the patterns can and cannot do

The scan (`INV-011`) proved this before the model was even built. OCR read it
at 93% confidence and got every character right — and the patterns still found
no totals, because that document says `Nettobetrag 830,00` where the digital
PDFs say `Nettobetrag 830,00 EUR`. Three patterns had to be widened for one
extra layout. A real inbox has hundreds.

The patterns in `reading.py` are fitted to the layouts in `testdata/`. A real
supplier might write `Rechnungs-Nr.` instead of `Rechnungsnummer:`, put the
totals in a box on the right, or call the net total `Gesamtbetrag netto`. The
patterns would find nothing, and would not know they had failed.

So they are a fast path, not the answer. The numbers have to agree with each
other before they are trusted: the line items must sum to the net, and net
plus VAT must equal the gross. Three figures do not agree by accident.

### Why a model is needed even for a perfect XML invoice

Payment terms are free text, even in the most machine-readable format there
is. This is a real field from `INV-002`, a valid ZUGFeRD invoice:

    <ram:Description>2% Skonto innerhalb 10 Tagen, 30 Tage netto.</ram:Description>

The next supplier writes `Skonto: 3/14, netto 30`. The one after that writes
`Bei Zahlung innerhalb von 8 Tagen gewähren wir 2% Nachlass`. No pattern
covers all three, and a missed Skonto on a 28.084,00 EUR invoice costs
561,68 EUR.

So the model reads that one sentence and returns two numbers: the percentage
and the number of days. Python checks both are in a sane range, does the
arithmetic, and decides whether the deadline is worth meeting. A nonsense
answer, a broken answer or an Ollama that is not running all produce the same
result: no Skonto found. **The model never touches money.**

## The export

An approval that never reaches the accounting system has changed nothing. The
accountant still types the invoice into DATEV by hand, and the tool has added
a screen instead of removing work.

So `datev.py` writes an EXTF Buchungsstapel: semicolons, Windows-1252,
amounts positive with a decimal comma, the direction in a separate Soll/Haben
flag, and the Belegdatum as TTMM because the year comes from the
Wirtschaftsjahr in the header.

Three things in it are worth knowing:

**One invoice can be more than one booking.** A line carries a single tax
rate. `INV-004` bills 7% on hotel rooms and 19% on parking, so it becomes two
bookings — 380,92 to account 3300 and 119,00 to 3400. Treating it as one
would put the wrong figures in the VAT return.

**The §13b decision becomes a field.** A Bauleistung books to account 3120
with tax key 94, which is what makes DATEV record the VAT owed and the VAT
reclaimed on both sides automatically. The check that decides it is in
`rules.py`; the account it maps to is in `testdata/master/datev.json`.

**Only approved invoices are exported.** A `FEHLER` or an unreadable document
is held back, and a batch with nothing in it raises an error rather than
writing an empty file — an empty Buchungsstapel imports cleanly and looks
like a run that worked.

## Known limits

**The chart of accounts is a guess.** `datev.json` uses SKR03 accounts that
are reasonable defaults, but a real deployment needs the client's own
accounts and their Steuerberater to confirm the tax keys. That is why they
live in configuration and not in the code.

**Skonto is assumed to be on the gross amount.** That is the normal German
convention, but a clause saying "Skonto auf den Nettobetrag" exists and would
be calculated 19% too high here. The model would need to extract the basis as
a third value alongside the percentage and the days.

**The §48 threshold is not implemented.** No withholding is due if payments to
a supplier stay under 5.000 EUR in the calendar year (15.000 EUR for a
landlord with only tax-free rental turnover). This check flags any amount. It
is a Freigrenze, not an allowance: once the year's total crosses it, every
payment including earlier ones is caught, so the rule needs a running annual
total per supplier.

**No test invoice triggers `price_over_order`.** Every invoice in `testdata/`
bills at the agreed price, so that rule is covered by unit tests only, not by
a document.

**Line items are matched to purchase order lines by exact description.** A
supplier who writes "Trockenbau Montage" where the order says "Trockenbau"
will not match, and the line is skipped rather than guessed at. Real systems
need item codes or fuzzy matching with a confidence floor.

**§13b and the permitted VAT rates come from master data, not from the
invoice text.** `suppliers.json` records which suppliers do construction work
and which rates each may charge. Nothing tries to infer that from the line
descriptions, because the judgement belongs to a person and a tax adviser.

## Running it

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q
```

OCR needs Tesseract with German language data, and Poppler:

```bash
brew install tesseract tesseract-lang poppler
```

The model needs [Ollama](https://ollama.com) and a 3 GB download:

```bash
ollama pull ministral-3:3b
```

Everything except the Skonto works without it.

## Where this is up to

Built:

- `rules.py` — nine checks, the status decision, and the function that runs them all
- `reading.py` — XRechnung and ZUGFeRD XML, digital PDFs, OCR for scans and photos
- `model.py` — the only place a model is used, with every answer range-checked
- `pipeline.py` — reads a document, looks up what the firm already knows, and judges it
- `datev.py` — writes the approved bookings as a DATEV Buchungsstapel
- `run.py` — the command-line runner
- `testdata/` — twelve invoices with known faults, and the generator that builds them

Not built yet:

- the review screen, so a person can correct a field before it is exported
- deployment behind nginx