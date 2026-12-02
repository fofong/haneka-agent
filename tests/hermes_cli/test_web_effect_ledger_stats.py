"""``GET /api/effect-ledger/stats`` — the read-only ledger card endpoint.

The endpoint reads the shared ``state.db`` directly (no ledger import, no
writes). The card contract: a missing DB or a missing ``effect_ledger``
table answers the empty structure with 200, never an error and never a
created file; a populated table answers ``{total, by_status, recent_20}``.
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
    home.mkdir()
    yield home
    monkeypatch.undo()


_SCHEMA = """CREATE TABLE effect_ledger (
    effect_id TEXT PRIMARY KEY,
    task_id TEXT,
    tool_name TEXT NOT NULL,
    args_hash TEXT NOT NULL,
    state TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    fence_token INTEGER NOT NULL DEFAULT 0,
    owner_pid INTEGER,
    owner_started_at INTEGER,
    lease_expires_at REAL,
    receipt TEXT,
    result TEXT,
    pause_identity TEXT,
    last_error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
)"""


def _seed(db_path, rows):
    conn = sqlite3.connect(str(db_path))
    conn.execute(_SCHEMA)
    conn.executemany(
        "INSERT INTO effect_ledger (effect_id, task_id, tool_name, args_hash, state,"
        " attempts, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()
    conn.close()


def test_missing_db_answers_empty_and_is_not_created(hermes_home, monkeypatch):
    client = _client(monkeypatch, hermes_home)
    resp = client.get("/api/effect-ledger/stats")
    assert resp.status_code == 200
    assert resp.json() == {"total": 0, "by_status": {}, "recent_20": []}
    assert not (hermes_home / "state.db").exists()


def test_db_without_table_answers_empty(hermes_home, monkeypatch):
    sqlite3.connect(str(hermes_home / "state.db")).close()
    client = _client(monkeypatch, hermes_home)
    resp = client.get("/api/effect-ledger/stats")
    assert resp.status_code == 200
    assert resp.json() == {"total": 0, "by_status": {}, "recent_20": []}


def test_totals_by_status_and_recent_order(hermes_home, monkeypatch):
    _seed(
        hermes_home / "state.db",
        [
            ("e1", "t1", "send_email", "h1", "confirmed", 1, 1.0, 100.0),
            ("e2", "t1", "create_ticket", "h2", "confirmed", 1, 2.0, 300.0),
            ("e3", "t2", "webhook_post", "h3", "uncertain", 2, 3.0, 200.0),
            ("e4", None, "webhook_post", "h4", "paused", 1, 4.0, 400.0),
        ],
    )
    client = _client(monkeypatch, hermes_home)
    body = client.get("/api/effect-ledger/stats").json()
    assert body["total"] == 4
    assert body["by_status"] == {"confirmed": 2, "uncertain": 1, "paused": 1}
    recent = body["recent_20"]
    assert len(recent) == 4
    assert [r["effect_id"] for r in recent] == ["e4", "e2", "e3", "e1"]
    assert recent[0]["tool_name"] == "webhook_post"
    assert recent[0]["state"] == "paused"
    assert "receipt" not in recent[0]  # card columns only, no payload spill


def test_recent_is_capped_at_twenty(hermes_home, monkeypatch):
    _seed(
        hermes_home / "state.db",
        [
            (f"e{i}", None, "tool", f"h{i}", "confirmed", 1, float(i), float(i))
            for i in range(25)
        ],
    )
    client = _client(monkeypatch, hermes_home)
    body = client.get("/api/effect-ledger/stats").json()
    assert body["total"] == 25
    assert len(body["recent_20"]) == 20
    assert body["recent_20"][0]["effect_id"] == "e24"
