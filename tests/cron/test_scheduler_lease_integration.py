"""B7 integration tests: the D2a job lease (cron/job_lease) wired into the firing path.

The gate lives in ``cron.scheduler.run_one_job`` — the seam every firing path crosses
(built-in ticker, external providers, direct API). With ``HERMES_JOB_LEASE`` ON a fire must
hold the job's lease: a live foreign lease books the occurrence as a terminal ``missed`` row
and the claimant stands down; an admitted fire stamps ``executions.lease_fence`` and releases
on completion. With the gate OFF the firing path is untouched (no lease calls, no lease
footprint on the ledger) — the zero-regression baseline.
"""

import sqlite3
import threading

import pytest

import cron.executions as ex
import cron.job_lease as jl
import cron.scheduler as s


@pytest.fixture(autouse=True)
def _shared_ledger(tmp_path, monkeypatch):
    """One executions.db shared by the ledger and the lease table (production layout)."""
    db = tmp_path / "executions.db"
    monkeypatch.setattr(ex, "EXECUTIONS_FILE", db)
    monkeypatch.setattr(jl, "EXECUTIONS_FILE", db)
    monkeypatch.delenv("HERMES_JOB_LEASE", raising=False)
    yield


def _patch_pipeline(monkeypatch, *, run_job=None):
    """Patch the job pipeline primitives (same style as test_run_one_job) and record order.
    ``run_job`` is an optional side effect inside the fake execution (e.g. block to hold the
    lease while a second instance ticks)."""
    calls = []
    lock = threading.Lock()

    def fake_run_job(job, *, defer_agent_teardown=None, **kw):
        with lock:
            calls.append(("run_job", job["id"]))
        if run_job is not None:
            run_job(job)
        return (True, "out", "final response", None)

    def fake_save(jid, out):
        calls.append(("save", jid))
        return f"/tmp/{jid}.txt"

    def fake_deliver(execution_id, job, content, **kwargs):
        calls.append(("enqueue", job["id"]))
        return {"status": "pending"}

    def fake_mark(jid, ok, err=None, delivery_error=None, **_kw):
        calls.append(("mark", jid, ok))

    monkeypatch.setattr(s, "run_job", fake_run_job)
    monkeypatch.setattr(s, "save_job_output", fake_save)
    monkeypatch.setattr("cron.delivery_queue.enqueue", fake_deliver)
    monkeypatch.setattr(s, "mark_job_run", fake_mark)
    return calls


def _rows():
    conn = sqlite3.connect(ex.EXECUTIONS_FILE)
    conn.row_factory = sqlite3.Row
    try:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT id, job_id, status, error, lease_fence FROM executions "
                "ORDER BY claimed_at, id")
        ]
    finally:
        conn.close()


def _table_names():
    conn = sqlite3.connect(ex.EXECUTIONS_FILE)
    try:
        return {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()


# --- gate OFF: zero-regression baseline ----------------------------------------------------------


def test_gate_off_fires_unchanged_and_leaves_no_lease_footprint(monkeypatch):
    calls = _patch_pipeline(monkeypatch)

    assert s.run_one_job({"id": "g-off", "name": "t", "deliver": "telegram"}) is True

    assert [c[0] for c in calls] == ["run_job", "save", "enqueue", "mark"]
    rows = _rows()
    assert len(rows) == 1
    assert rows[0]["status"] == "completed"
    assert rows[0]["lease_fence"] is None  # column exists (B2), never stamped
    # The lease table was never opened: no job_leases footprint at all.
    assert "job_leases" not in _table_names()


# --- gate ON: admitted fire ----------------------------------------------------------------------


def test_gate_on_free_lease_executes_and_stamps_fence(monkeypatch):
    monkeypatch.setenv("HERMES_JOB_LEASE", "1")
    calls = _patch_pipeline(monkeypatch)

    assert s.run_one_job({"id": "g-on", "name": "t", "deliver": "telegram"}) is True

    assert [c[0] for c in calls] == ["run_job", "save", "enqueue", "mark"]
    rows = _rows()
    assert len(rows) == 1
    assert rows[0]["status"] == "completed"
    assert rows[0]["lease_fence"] == 1  # first fence issued for this job


def test_gate_on_lease_released_after_run(monkeypatch):
    """Completion releases the lease: a different instance may take it immediately, and the
    takeover bumps the fence (monotonic per job — the released row is expired in place)."""
    monkeypatch.setenv("HERMES_JOB_LEASE", "1")
    _patch_pipeline(monkeypatch)

    s.run_one_job({"id": "rel", "name": "t", "deliver": "telegram"})

    assert jl.acquire("rel", "other-instance:1") == 2


# --- gate ON: refused fire (live foreign lease) ---------------------------------------------------


def test_gate_on_foreign_lease_skips_and_books_missed(monkeypatch):
    monkeypatch.setenv("HERMES_JOB_LEASE", "1")
    assert jl.acquire("skip-me", "other-instance:999") == 1  # live foreign holder
    calls = _patch_pipeline(monkeypatch)

    assert s.run_one_job({"id": "skip-me", "name": "t", "deliver": "telegram"}) is True

    assert calls == []  # nothing executed, no job-state writes
    rows = _rows()
    assert len(rows) == 1
    assert rows[0]["status"] == "missed"
    assert "lease held by another instance" in rows[0]["error"]


def test_gate_on_preexisting_claimed_row_closed_as_missed(monkeypatch):
    """The builtin ticker / provider claim open their ``claimed`` receipt BEFORE dispatch; a
    lease skip must close THAT row as missed, not leave it for recovery to mark ``unknown``."""
    monkeypatch.setenv("HERMES_JOB_LEASE", "1")
    execution = ex.create_execution("pre", source="builtin")
    assert jl.acquire("pre", "other-instance:7") == 1
    calls = _patch_pipeline(monkeypatch)

    assert s.run_one_job({
        "id": "pre", "name": "t", "deliver": "telegram",
        "execution_id": execution["id"]}) is True

    assert calls == []
    row = ex.get_execution(execution["id"])
    assert row["status"] == "missed"
    assert "lease held by another instance" in row["error"]
    # No second (duplicate missed) row was booked for the skipped attempt.
    assert len(_rows()) == 1


# --- gate ON: concurrent double tick, cross-instance ----------------------------------------------


def test_gate_on_concurrent_double_tick_only_one_executes(monkeypatch):
    """Two scheduler instances tick the same due job at once: the lease winner runs the job
    (fence stamped), the loser books a ``missed`` row and never touches the pipeline."""
    monkeypatch.setenv("HERMES_JOB_LEASE", "1")
    started = threading.Event()
    hold = threading.Event()

    def blocker(job):
        started.set()
        assert hold.wait(10), "test deadlock: release never set"

    calls = _patch_pipeline(monkeypatch, run_job=blocker)
    # Two identities for one process: the holder id is resolved per ticking thread.
    monkeypatch.setattr(
        s, "_lease_holder_id",
        lambda: "instance-A" if threading.current_thread().name == "tick-A" else "instance-B")

    results = {}

    def tick_a():
        results["A"] = s.run_one_job({"id": "race", "name": "t", "deliver": "telegram"})

    thread_a = threading.Thread(target=tick_a, name="tick-A")
    thread_a.start()
    assert started.wait(10), "instance A never entered the job"
    # Instance B ticks while A holds the lease mid-run: it must stand down.
    ok_b = s.run_one_job({"id": "race", "name": "t", "deliver": "telegram"})
    hold.set()
    thread_a.join(10)

    assert results["A"] is True and ok_b is True
    executed = [c for c in calls if c[0] == "run_job"]
    assert executed == [("run_job", "race")]  # exactly one execution across both ticks
    rows = _rows()
    winners = [r for r in rows if r["status"] == "completed"]
    skipped = [r for r in rows if r["status"] == "missed"]
    assert len(winners) == 1 and winners[0]["lease_fence"] == 1
    assert len(skipped) == 1 and skipped[0]["lease_fence"] is None
