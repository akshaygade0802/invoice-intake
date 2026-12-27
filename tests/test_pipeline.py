from datetime import date
from decimal import Decimal
import json
from model import Skonto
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
    _, status, findings, _invoice = results[invoice_id]
    want = EXPECTED[invoice_id]
    assert status == want["status"]
    assert [f.code for f in findings] == want["findings"]


@pytest.mark.xfail(
    strict=True,
    reason="Without a model, free-text Skonto terms cannot be read.",
)
def test_the_skonto_is_missed_without_a_model(results):
    _, status, findings, _invoice = results["INV-002"]
    assert status == "GEPRUEFT_MIT_HINWEIS"
    assert [f.code for f in findings] == ["skonto_deadline"]


def test_the_model_closes_the_skonto_gap():
    # A fake standing in for ministral-3. The point is the wiring, not the
    # model: once the terms are read, INV-002 becomes a hint, not a pass.
    fake = lambda terms: Skonto(10, Decimal("2"), "model")
    results = {
        row[0]: row
        for row in process_folder(INVOICES, date(2026, 12, 8), read_terms=fake)
    }
    _, status, findings, _invoice = results["INV-002"]
    assert status == "GEPRUEFT_MIT_HINWEIS"
    assert [f.code for f in findings] == ["skonto_deadline"]
    assert "561.68" in findings[0].message


def test_an_unreadable_document_comes_back_without_an_invoice(results):
    # The photo. Nothing to export, nothing to book, nothing to judge.
    _, status, findings, invoice = results["INV-003"]
    assert status == "PRUEFUNG_NOETIG"
    assert invoice is None
    assert [f.code for f in findings] == ["document_unreadable"]
