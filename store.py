"""What the reviewers did: corrections and approvals.

Two tables, both append-only. A correction records what was extracted AND
what it should have been, because the pair is the useful part: the old value
alone is a bug report, the new value alone is a number nobody can check.

Every query is parameterised. Building SQL by pasting strings together is how
a supplier called O'Brien & Co breaks your database, never mind an attacker.
"""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(__file__).parent / "state" / "intake.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS corrections (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT    NOT NULL,
    invoice_id  TEXT    NOT NULL,
    field       TEXT    NOT NULL,
    extracted   TEXT,
    corrected   TEXT    NOT NULL,
    source      TEXT,
    who         TEXT
);

CREATE TABLE IF NOT EXISTS approvals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT    NOT NULL,
    invoice_id  TEXT    NOT NULL,
    status      TEXT    NOT NULL,
    who         TEXT
);

CREATE INDEX IF NOT EXISTS corrections_by_invoice ON corrections (invoice_id);
CREATE INDEX IF NOT EXISTS approvals_by_invoice   ON approvals   (invoice_id);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path=None):
    # Looked up when called, not when defined, so tests can point it at a
    # temporary file. A default argument would freeze the old path forever.
    path = Path(path or DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)
    return connection


def record_correction(connection, invoice_id, field, extracted, corrected,
                      source=None, who=None) -> int:
    cursor = connection.execute(
        "INSERT INTO corrections (at, invoice_id, field, extracted, corrected,"
        " source, who) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (now(), invoice_id, field, extracted, corrected, source, who),
    )
    connection.commit()
    return cursor.lastrowid


def corrections_for(connection, invoice_id) -> list:
    rows = connection.execute(
        "SELECT * FROM corrections WHERE invoice_id = ? ORDER BY id",
        (invoice_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def all_corrections(connection) -> list:
    rows = connection.execute("SELECT * FROM corrections ORDER BY id").fetchall()
    return [dict(r) for r in rows]


def corrections_by_field(connection) -> list:
    """Which field is corrected most. That is where extraction is weakest."""
    rows = connection.execute(
        "SELECT field, COUNT(*) AS n FROM corrections"
        " GROUP BY field ORDER BY n DESC, field"
    ).fetchall()
    return [dict(r) for r in rows]


def latest_corrections(connection) -> dict:
    """What each field was last corrected to: {invoice_id: {field: value}}.

    Latest, not every: a field corrected twice ends up at the second value.
    The whole history stays in the table either way, so nothing is lost.
    """
    rows = connection.execute(
        "SELECT invoice_id, field, corrected FROM corrections c WHERE c.id ="
        " (SELECT MAX(d.id) FROM corrections d"
        "  WHERE d.invoice_id = c.invoice_id AND d.field = c.field)"
    ).fetchall()

    out = {}
    for row in rows:
        out.setdefault(row["invoice_id"], {})[row["field"]] = row["corrected"]
    return out


def record_approval(connection, invoice_id, status, who=None) -> int:
    cursor = connection.execute(
        "INSERT INTO approvals (at, invoice_id, status, who) VALUES (?, ?, ?, ?)",
        (now(), invoice_id, status, who),
    )
    connection.commit()
    return cursor.lastrowid


def approved_ids(connection) -> set:
    """Invoices whose latest decision was an approval.

    Latest, not any: an invoice approved and then sent back is not approved.
    """
    rows = connection.execute(
        "SELECT invoice_id, status FROM approvals a WHERE a.id ="
        " (SELECT MAX(b.id) FROM approvals b WHERE b.invoice_id = a.invoice_id)"
    ).fetchall()
    return {r["invoice_id"] for r in rows if r["status"] == "approved"}