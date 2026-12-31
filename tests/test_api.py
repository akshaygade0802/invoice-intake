import pytest

import api
import store


@pytest.fixture(scope="session")
def read_once():
    """Reading twelve documents costs seconds, most of it OCR. Do it once."""
    api.build_state()
    return {k: dict(v) for k, v in api.STATE["results"].items()}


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
    # INV-008 states 6.986,00 but its lines come to 6.968,00. Correcting the
    # stated net clears that complaint and raises a different one: net plus
    # VAT no longer equals the stated gross. Still wrong, correctly so.
    before = client.get("/api/invoices/INV-008").get_json()
    assert [f["code"] for f in before["findings"]] == ["totals_mismatch"]

    body = client.post(
        "/api/invoices/INV-008/corrections",
        json={"field": "stated_net", "value": "6968.00", "who": "akshay"},
    ).get_json()

    assert body["was"] == "6986.00"
    assert body["now"] == "6968.00"
    assert "8291.92" in body["findings"][0]["message"]

    after = client.get("/api/invoices/INV-008").get_json()
    assert len(after["corrections"]) == 1
    assert after["corrections"][0]["extracted"] == "6986.00"


def test_a_clean_invoice_stays_clean_after_a_correction(client):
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
