# invoice-intake

Checks German construction invoices against master data (suppliers, purchase
orders, delivery notes) and gives each one a status and finding codes. The
test set, the finding codes and the statuses are described in
`testdata/README.md`.

## Rules

1. **`testdata/expected.json` is the source of truth.** If the code disagrees
   with it, the code is wrong. Fix the code, never the expectation.

2. **The model reads messy input. Python decides.** A model may only turn
   messy input into fields. No model is involved in arithmetic, VAT, matching
   against master data, or the verdict. Those are plain Python.

3. **Money is `Decimal`, never `float`.** Build amounts from strings
   (`Decimal("8000.00")`), never from floats.

4. **SQL uses parameterised queries**, with `?` placeholders and a params
   tuple. Never f-strings, `%` or `.format()` to build SQL.

   ```python
   cur.execute("SELECT * FROM invoices WHERE number = ? AND gross = ?", (number, str(gross)))
   ```

5. **Reading order, cheapest first:** embedded/standalone XML (ZUGFeRD,
   XRechnung), then pdfplumber text, then OCR. Only fall through to the next
   step when the cheaper one yields nothing.

6. **An unreadable document is `PRUEFUNG_NOETIG`.** Extract no fields from it
   and judge nothing. Its only finding is `document_unreadable`, and its
   `fields` are empty (see INV-003 in `expected.json`).
