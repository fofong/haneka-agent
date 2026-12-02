"""``GET /api/recovery/timeline`` — the read-only recovery/lease timeline endpoint.

The endpoint reads ``cron/executions.db`` directly (no ledger import, no writes).
The card contract: a missing DB or missing tables answer the empty structure
with 200, never an error and never a created file; populated ledgers answer a
merged, time-descending event list (missed / recovery / handoff / incident)
plus the current job leases.
"""

import sqlite3
import time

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


_EXECUTIONS = """CREATE TABLE executions (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    claimed_at TEXT,
    finished_at TEXT,
    handoff_pending INTEGER NOT NULL DEFAULT 0,
    handoff_started_at REAL,
    lease_fence INTEGER,
    delivery_outcome TEXT,
    scheduled_instant TEXT
)"""
_INCIDENTS = """CREATE TABLE cron_incidents (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    state TEXT NOT NULL,
    failure_type TEXT NOT NULL DEFAULT 'unknown',
    error TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
)"""
_LEASES = """CREATE TABLE job_leases (
    job_id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    fence INTEGER NOT NULL,
    acquired_at REAL NOT NULL,
    expires_at REAL NOT NULL
)"""


def _db(hermes_home):
    conn = sqlite3.connect(str(hermes_home / "cron" / "executions.db"))
    conn.execute(_EXECUTIONS)
    return conn


def test_missing_db_answers_empty_and_is_not_created(hermes_home, monkeypatch):
    client = _client(monkeypatch, hermes_home)
    resp = client.get("/api/recovery/timeline")
    assert resp.status_code == 200
    assert resp.json() == {
        "events": [],
        "leases": [],
        "totals": {"events": 0, "leases": 0},
    }
    assert not (hermes_home / "cron" / "executions.db").exists()


def test_db_without_tables_answers_empty(hermes_home, monkeypatch):
    sqlite3.connect(str(hermes_home / "cron" / "executions.db")).close()
    client = _client(monkeypatch, hermes_home)
    resp = client.get("/api/recovery/timeline")
    assert resp.status_code == 200
    assert resp.json() == {
        "events": [],
        "leases": [],
        "totals": {"events": 0, "leases": 0},
    }


def test_events_merge_executions_and_incidents_time_descending(
    hermes_home, monkeypatch
):
    conn = _db(hermes_home)
    conn.execute(_INCIDENTS)
    conn.executemany(
        "INSERT INTO executions (id, job_id, status, error, claimed_at, finished_at,"
        " handoff_pending, handoff_started_at, lease_fence) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            # missed row carrying the B3b resume_hint in its error text
            (
                "m1",
                "j1",
                "missed",
                "missed ×2 (machine off); resume_hint: kind=transient resumable=True backoff=60/240/960",
                "2026-11-15T01:00:00",
                "2026-11-15T01:00:00",
                0,
                None,
                None,
            ),
            # unknown = proved-dead owner → recovery verdict
            (
                "u1",
                "j2",
                "unknown",
                "owner gone",
                "2026-11-15T02:00:00",
                "2026-11-15T03:00:00",
                0,
                None,
                7,
            ),
            # open handoff (still running, retry in flight)
            ("h1", "j3", "running", None, "2026-11-15T04:00:00", None, 1, None, None),
            # a plain completed run never enters the timeline
            (
                "c1",
                "j4",
                "completed",
                None,
                "2026-11-15T02:30:00",
                "2026-11-15T02:35:00",
                0,
                None,
                None,
            ),
        ],
    )
    conn.execute(
        "INSERT INTO cron_incidents (id, job_id, state, failure_type, error, last_seen_at)"
        " VALUES ('i1', 'j2', 'alerted', 'timeout', 'timed out after 60s', '2026-11-15T02:30:00')"
    )
    conn.commit()
    conn.close()

    body = _client(monkeypatch, hermes_home).get("/api/recovery/timeline").json()
    kinds = {(e["kind"], e["job_id"]) for e in body["events"]}
    assert kinds == {
        ("missed", "j1"),
        ("recovery", "j2"),
        ("handoff", "j3"),
        ("incident", "j2"),
    }
    assert body["totals"]["events"] == 4
    # time-descending: handoff 04:00 > recovery 03:00 > incident 02:30 > missed 01:00
    assert [e["job_id"] for e in body["events"]] == ["j3", "j2", "j2", "j1"]
    missed = next(e for e in body["events"] if e["kind"] == "missed")
    assert "resume_hint" in missed["detail"]
    recovery = next(e for e in body["events"] if e["kind"] == "recovery")
    assert recovery["lease_fence"] == 7
    incident = next(e for e in body["events"] if e["kind"] == "incident")
    assert incident["detail"].startswith("timeout:")
    assert incident["status"] == "alerted"
    assert body["leases"] == []


def test_leases_report_live_flag(hermes_home, monkeypatch):
    conn = _db(hermes_home)
    now = time.time()
    conn.execute(_LEASES)
    conn.executemany(
        "INSERT INTO job_leases (job_id, owner, fence, acquired_at, expires_at) VALUES (?, ?, ?, ?, ?)",
        [
            ("j1", "owner-a", 3, now - 30, now + 90),
            ("j2", "owner-b", 1, now - 300, now - 60),
        ],
    )
    conn.commit()
    conn.close()

    body = _client(monkeypatch, hermes_home).get("/api/recovery/timeline").json()
    by_job = {l["job_id"]: l for l in body["leases"]}
    assert by_job["j1"]["live"] is True
    assert by_job["j1"]["fence"] == 3
    assert by_job["j2"]["live"] is False
    assert body["totals"]["leases"] == 2


def test_events_capped_at_fifty(hermes_home, monkeypatch):
    conn = _db(hermes_home)
    conn.executemany(
        "INSERT INTO executions (id, job_id, status, error, claimed_at, finished_at,"
        " handoff_pending, handoff_started_at, lease_fence) VALUES (?, ?, 'unknown', 'gone',"
        " ?, ?, 0, NULL, NULL)",
        [
            (
                f"u{i}",
                f"j{i}",
                f"2026-11-15T{i // 60:02d}:{i % 60:02d}:00",
                f"2026-11-15T{i // 60:02d}:{i % 60:02d}:30",
            )
            for i in range(60)
        ],
    )
    conn.commit()
    conn.close()

    body = _client(monkeypatch, hermes_home).get("/api/recovery/timeline").json()
    assert len(body["events"]) == 50
    assert body["totals"]["events"] == 50
