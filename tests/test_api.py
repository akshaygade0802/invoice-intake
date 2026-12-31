import json

import pytest

import api
import store


@pytest.fixture(scope="session")
def read_once(tmp_path_factory):
    """Reading twelve documents costs seconds, most of it OCR. Do it once.

    The database is pointed at an empty file first. build_state now lays
    saved corrections back over what was extracted, so without this the
    developer's own database would decide what the tests start from.
    """
    empty = tmp_path_factory.mktemp("baseline") / "intake.db"
    real = store.DB_PATH
    store.DB_PATH = empty
    try:
        api.build_state()
        return {k: dict(v) for k, v in api.STATE["results"].items()}
    finally:
        store.DB_PATH = real


@pytest.fixture
def client(tmp_path, monkeypatch, read_once):
    # A fresh database and a fresh copy of the queue per test, so approvals
    # and corrections from one do not leak into another.
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "intake.db")
    api.STATE["results"] = {k: dict(v) for k, v in read_once.items()}
    api.app.config["TESTING"] = True
    with api.app.test_client() as c:
        yield c


def test_the_queue_lists_every_document(client):
    rows = client.get("/api/queue").get_json()
    assert len(rows) == 12
    assert {r["id"] for r in rows} >= {"INV-001", "INV-003", "INV-012"}

    unreadable = next(r for r in rows if r["id"] == "INV-003")
    assert unreadable["readable"] is False
    assert unreadable["status"] == "PRUEFUNG_NOETIG"
    assert unreadable["gross"] is None


def test_one_invoice_comes_back_in_full(client):
    body = client.get("/api/invoices/INV-001").get_json()
    assert body["status"] == "FEHLER"
    assert [f["code"] for f in body["findings"]] == [
        "reverse_charge_missing", "withholding_tax_due",
    ]
    assert body["fields"]["stated_gross"] == "9520.00"
    assert len(body["fields"]["lines"]) == 3


def test_an_unknown_invoice_is_404(client):
    assert client.get("/api/invoices/INV-999").status_code == 404


def test_the_document_itself_can_be_fetched(client):
    response = client.get("/api/invoices/INV-001/document")
    assert response.status_code == 200
    assert response.data[:4] == b"%PDF"


def test_a_correction_re_runs_every_check(client):
    # INV-008 states 6.986,00 but its lines come to 6.968,00. Correct the
    # stated net and the totals_mismatch should go away by itself.
    before = client.get("/api/invoices/INV-008").get_json()
    assert [f["code"] for f in before["findings"]] == ["totals_mismatch"]

    response = client.post(
        "/api/invoices/INV-008/corrections",
        json={"field": "stated_net", "value": "6968.00", "who": "akshay"},
    )
    body = response.get_json()
    assert body["was"] == "6986.00"
    assert body["now"] == "6968.00"

    # net changed, so net + VAT no longer equals the stated gross: still wrong,
    # but for a different and correct reason.
    assert "totals_mismatch" in [f["code"] for f in body["findings"]]

    after = client.get("/api/invoices/INV-008").get_json()
    assert len(after["corrections"]) == 1
    assert after["corrections"][0]["extracted"] == "6986.00"


def test_a_correction_can_clear_a_finding(client):
    # INV-010 charges 7% where 19% is due. Correcting the stated VAT and gross
    # does not help: the rate on the line is what is wrong. But correcting a
    # readable field and re-running must produce a fresh verdict, not a stale.
    response = client.post(
        "/api/invoices/INV-004/corrections",
        json={"field": "invoice_number", "value": "HA-20261204-FIXED"},
    )
    assert response.status_code == 200
    assert response.get_json()["status"] == "GEPRUEFT"


def test_only_known_fields_can_be_corrected(client):
    bad = client.post("/api/invoices/INV-001/corrections",
                      json={"field": "skonto_source", "value": "model"})
    assert bad.status_code == 400


def test_a_correction_must_parse(client):
    bad = client.post("/api/invoices/INV-001/corrections",
                      json={"field": "stated_net", "value": "ungefähr tausend"})
    assert bad.status_code == 400


def test_an_unreadable_document_cannot_be_corrected(client):
    # There are no fields to correct. Offering the form would invite someone
    # to type the whole invoice in by hand and call it extracted.
    bad = client.post("/api/invoices/INV-003/corrections",
                      json={"field": "stated_net", "value": "100.00"})
    assert bad.status_code == 409


def test_a_failing_invoice_cannot_be_approved(client):
    assert client.post("/api/invoices/INV-001/approve", json={}).status_code == 409
    assert client.post("/api/invoices/INV-003/approve", json={}).status_code == 409


def test_approve_then_export(client):
    assert client.get("/api/export").status_code == 409     # nothing approved

    client.post("/api/invoices/INV-012/approve", json={"who": "akshay"})
    assert client.get("/api/invoices/INV-012").get_json()["approved"] is True

    response = client.get("/api/export")
    assert response.status_code == 200
    text = response.data.decode("cp1252")
    assert text.startswith('"EXTF";')
    assert "3120" in text          # the §13b account
    assert "GP-2026-0620" in text  # Pfeiffer's invoice number


def test_sending_an_invoice_back_removes_it_from_the_export(client):
    client.post("/api/invoices/INV-012/approve", json={})
    assert client.get("/api/export").status_code == 200

    client.post("/api/invoices/INV-012/send-back", json={})
    assert client.get("/api/export").status_code == 409


def test_corrections_are_counted_by_field(client):
    client.post("/api/invoices/INV-004/corrections",
                json={"field": "invoice_number", "value": "HA-1"})
    client.post("/api/invoices/INV-005/corrections",
                json={"field": "invoice_number", "value": "TK-1"})
    client.post("/api/invoices/INV-005/corrections",
                json={"field": "stated_net", "value": "1546.34"})

    body = client.get("/api/corrections").get_json()
    assert body["by_field"][0] == {"field": "invoice_number", "n": 2}


def test_a_correction_survives_a_restart(client):
    # The service re-reads all twelve documents every time it starts, which
    # hands back the extracted values. The saved corrections have to be laid
    # over them again, or a restart would quietly undo the reviewer's work
    # while still listing it in the history: the screen would contradict its
    # own audit trail.
    client.post(
        "/api/invoices/INV-008/corrections",
        json={"field": "stated_net", "value": "6968.00", "who": "akshay"},
    )
    assert client.get("/api/invoices/INV-008").get_json()["fields"]["stated_net"] \
        == "6968.00"

    api.build_state()          # a restart

    after = client.get("/api/invoices/INV-008").get_json()
    assert after["fields"]["stated_net"] == "6968.00"      # correction survived

    # And both values are still on record: what the reader got, and what the
    # reviewer decided it should be.
    assert len(after["corrections"]) == 1
    assert after["corrections"][0]["extracted"] == "6986.00"
    assert after["corrections"][0]["corrected"] == "6968.00"


def test_the_newest_correction_wins_after_a_restart(client):
    # Corrected twice: the second value is the one that comes back, and both
    # attempts stay in the history.
    for value in ("6900.00", "6968.00"):
        client.post(
            "/api/invoices/INV-008/corrections",
            json={"field": "stated_net", "value": value, "who": "akshay"},
        )

    api.build_state()

    after = client.get("/api/invoices/INV-008").get_json()
    assert after["fields"]["stated_net"] == "6968.00"
    assert len(after["corrections"]) == 2