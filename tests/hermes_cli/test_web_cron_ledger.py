"""``GET /api/cron/ledger`` — missed-run ledger + delivery receipts blocks.

The endpoint reads ``cron/executions.db`` directly (no ledger import, no
writes). The card contract: a missing DB or a missing ``executions`` table
answers the empty structure with 200, never an error and never a created
file; ``missed`` carries only ``missed`` rows (their error text holds the B3b
resume_hint), ``deliveries`` only rows whose ``delivery_outcome`` was settled.
"""

import sqlite3

import pytest
from starlette.testclient import TestClient

from hermes_cli import web_server


def _client(monkeypatch, hermes_home):
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    for key, value in (("auth_required", False), ("bound_host", None)):
        monkeypatch.setattr(web_server.app.state, key, value, raising=False)
    client = TestClient(web_server.app)
    client.headers[web_server._SESSION_HEADER_NAME] = web_server._SESSION_TOKEN
    return client


@pytest.fixture
def hermes_home(tmp_path, monkeypatch):
    home = tmp_path / "hermes"
    (home / "cron").mkdir(parents=True)
    yield home
    monkeypatch.undo()


_SCHEMA = """CREATE TABLE executions (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    claimed_at TEXT,
    finished_at TEXT,
    delivery_outcome TEXT,
    scheduled_instant TEXT
)"""


def _seed(db_path, rows):
    conn = sqlite3.connect(str(db_path))
    conn.execute(_SCHEMA)
    conn.executemany(
        "INSERT INTO executions (id, job_id, status, error, claimed_at, finished_at,"
        " delivery_outcome, scheduled_instant) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()
    conn.close()


def test_missing_db_answers_empty_and_is_not_created(hermes_home, monkeypatch):
    client = _client(monkeypatch, hermes_home)
    resp = client.get("/api/cron/ledger")
    assert resp.status_code == 200
    assert resp.json() == {
        "missed": [],
        "missed_total": 0,
        "deliveries": [],
        "deliveries_total": 0,
    }
    assert not (hermes_home / "cron" / "executions.db").exists()


def test_db_without_table_answers_empty(hermes_home, monkeypatch):
    sqlite3.connect(str(hermes_home / "cron" / "executions.db")).close()
    client = _client(monkeypatch, hermes_home)
    resp = client.get("/api/cron/ledger")
    assert resp.status_code == 200
    assert resp.json() == {
        "missed": [],
        "missed_total": 0,
        "deliveries": [],
        "deliveries_total": 0,
    }


def test_missed_and_delivery_blocks(hermes_home, monkeypatch):
    _seed(
        hermes_home / "cron" / "executions.db",
        [
            (
                "m1",
                "j1",
                "missed",
                "missed ×2 (machine off); resume_hint: kind=transient",
                "2026-11-14T01:00:00",
                "2026-11-14T01:00:00",
                None,
                "2026-11-14T00:00:00",
            ),
            (
                "m2",
                "j2",
                "missed",
                "missed ×1 (gateway stopped); resume_hint: kind=config resumable=False",
                "2026-11-15T01:00:00",
                "2026-11-15T01:00:00",
                None,
                "2026-11-15T00:00:00",
            ),
            (
                "d1",
                "j3",
                "completed",
                None,
                "2026-11-15T02:00:00",
                "2026-11-15T02:05:00",
                "delivered",
                None,
            ),
            (
                "d2",
                "j4",
                "failed",
                "boom",
                "2026-11-15T03:00:00",
                "2026-11-15T03:05:00",
                "failed",
                None,
            ),
            # a settled run without a delivery outcome is not a receipt
            (
                "c1",
                "j5",
                "completed",
                None,
                "2026-11-15T04:00:00",
                "2026-11-15T04:05:00",
                None,
                None,
            ),
        ],
    )
    client = _client(monkeypatch, hermes_home)
    body = client.get("/api/cron/ledger").json()

    assert body["missed_total"] == 2
    assert [m["id"] for m in body["missed"]] == ["m2", "m1"]  # newest first
    assert "resume_hint" in body["missed"][0]["error"]
    assert body["missed"][0]["scheduled_instant"] == "2026-11-15T00:00:00"

    assert body["deliveries_total"] == 2
    assert [d["id"] for d in body["deliveries"]] == ["d2", "d1"]
    assert body["deliveries"][0]["delivery_outcome"] == "failed"
    assert body["deliveries"][1]["delivery_outcome"] == "delivered"
    assert all("error" not in d for d in body["deliveries"])  # receipt columns only


def test_blocks_capped_at_fifty(hermes_home, monkeypatch):
    _seed(
        hermes_home / "cron" / "executions.db",
        [
            (
                f"m{i}",
                f"j{i}",
                "missed",
                "missed ×1",
                f"2026-11-{(i % 28) + 1:02d}T00:00:00",
                f"2026-11-{(i % 28) + 1:02d}T00:00:00",
                None,
                None,
            )
            for i in range(60)
        ],
    )
    client = _client(monkeypatch, hermes_home)
    body = client.get("/api/cron/ledger").json()
    assert body["missed_total"] == 60
    assert len(body["missed"]) == 50
