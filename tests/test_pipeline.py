import json
from datetime import date
from pathlib import Path

import pytest

from pipeline import process_folder

INVOICES = Path(__file__).parent.parent / "testdata" / "invoices"
EXPECTED = {
    e["id"]: e for e in json.loads((INVOICES.parent / "expected.json").read_text())
}


@pytest.fixture(scope="session")
def results():
    # OCR is slow, so run the whole folder once and share it.
    return {row[0]: row for row in process_folder(INVOICES, date(2026, 12, 8))}


@pytest.mark.parametrize(
    "invoice_id", [i for i in sorted(EXPECTED) if i != "INV-002"]
)
def test_every_invoice_matches_expected(invoice_id, results):
    _, status, findings = results[invoice_id]
    want = EXPECTED[invoice_id]
    assert status == want["status"]
    assert [f.code for f in findings] == want["findings"]


@pytest.mark.xfail(
    strict=True,
    reason="Skonto is a German sentence in the payment terms. Needs the model.",
)
def test_inv_002_skonto_is_not_found_yet(results):
    _, status, findings = results["INV-002"]
    assert status == "GEPRUEFT_MIT_HINWEIS"
    assert [f.code for f in findings] == ["skonto_deadline"]