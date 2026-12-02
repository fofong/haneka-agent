"""Tests for the D2a job lease on executions.db (cron/job_lease.py).

One live holder per job, takeover only past expiry with a fence bump, CAS'd renew/release,
zombie-commit rejection, the additive ``lease_fence`` stamp column on the executions ledger, and
the mandated counter-example: with the gate off, concurrent double-run is admitted (the bare-run
baseline the fencing fixtures prove against).
"""

import pytest

from cron import job_lease as jl


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    db = tmp_path / "executions.db"
    monkeypatch.setattr(jl, "EXECUTIONS_FILE", db)
    monkeypatch.delenv("HERMES_JOB_LEASE", raising=False)
    yield


def _on(monkeypatch):
    monkeypatch.setenv("HERMES_JOB_LEASE", "1")


def _off(monkeypatch):
    monkeypatch.setenv("HERMES_JOB_LEASE", "0")


# --- gate -------------------------------------------------------------------------------------------


def test_default_off(monkeypatch):
    assert jl.job_lease_enabled() is False
    assert jl.job_lease_enabled(config={}) is False
    assert jl.job_lease_enabled(config={"cron": {"job_lease": "on"}}) is True


# --- lease basics -----------------------------------------------------------------------------------


def test_live_lease_denies_second_owner(monkeypatch):
    _on(monkeypatch)
    assert jl.acquire("job-1", "ownerA") == 1
    assert jl.acquire("job-1", "ownerB") is None  # live lease: B stands down
    assert jl.acquire("job-1", "ownerA") == 1  # same owner keeps its fence


def test_expired_takeover_bumps_fence_and_zombie_is_refused(monkeypatch):
    _on(monkeypatch)
    f1 = jl.acquire("job-1", "zombie", ttl_seconds=-1.0)  # already expired on arrival
    assert f1 == 1
    f2 = jl.acquire("job-1", "successor")
    assert f2 == f1 + 1  # takeover bumps the fence
    assert jl.commit_fenced("job-1", "zombie", f1) is False  # zombie commit rejected
    assert jl.commit_fenced("job-1", "successor", f2) is True


def test_renew_and_release_are_cas_gated(monkeypatch):
    _on(monkeypatch)
    f = jl.acquire("job-2", "ownerA")
    assert jl.renew("job-2", "ownerA", f) is True
    assert jl.renew("job-2", "ownerB", f) is False  # foreign owner cannot renew
    assert jl.release("job-2", "ownerB", f) is False  # foreign owner cannot evict
    assert jl.release("job-2", "ownerA", f) is True
    assert jl.acquire("job-2", "ownerB") == f + 1  # released: fresh fence for B


def test_expired_lease_cannot_commit_even_without_takeover(monkeypatch):
    _on(monkeypatch)
    f = jl.acquire("job-3", "sleeper", ttl_seconds=-1.0)
    assert (
        jl.commit_fenced("job-3", "sleeper", f) is False
    )  # own lease lapsed -> no commit


# --- single call surface ------------------------------------------------------------------------------


def test_gate_admits_holder_denies_intruder(monkeypatch):
    _on(monkeypatch)
    allowed_a, fence_a = jl.lease_gate("job-4", "A")
    allowed_b, fence_b = jl.lease_gate("job-4", "B")
    assert (allowed_a, fence_a) == (True, 1)
    assert (allowed_b, fence_b) == (False, None)


# --- additive stamp column ----------------------------------------------------------------------------


def test_lease_fence_column_and_stamp(monkeypatch):
    _on(monkeypatch)
    from cron import executions as ex

    monkeypatch.setattr(ex, "EXECUTIONS_FILE", jl.EXECUTIONS_FILE)
    with (
        ex._transaction() as conn
    ):  # initializes the executions schema incl. the additive column
        cols = {r[1] for r in conn.execute("PRAGMA table_info(executions)")}
        assert "lease_fence" in cols
        conn.execute(
            """INSERT INTO executions (id, job_id, source, process_id, pid, status, claimed_at)
               VALUES ('e1', 'job-5', 'test', 'p', 1, 'running', '2026-01-01T00:00:00+00:00')"""
        )
    jl.stamp_execution_fence("e1", 7)
    with ex._transaction() as conn:
        assert (
            conn.execute("SELECT lease_fence FROM executions WHERE id='e1'").fetchone()[
                0
            ]
            == 7
        )


def test_stamp_is_noop_when_gate_off(monkeypatch):
    _off(monkeypatch)
    from cron import executions as ex

    monkeypatch.setattr(ex, "EXECUTIONS_FILE", jl.EXECUTIONS_FILE)
    with ex._transaction() as conn:
        conn.execute(
            """INSERT INTO executions (id, job_id, source, process_id, pid, status, claimed_at)
               VALUES ('e2', 'job-6', 'test', 'p', 1, 'running', '2026-01-01T00:00:00+00:00')"""
        )
    jl.stamp_execution_fence("e2", 9)
    with ex._transaction() as conn:
        assert (
            conn.execute("SELECT lease_fence FROM executions WHERE id='e2'").fetchone()[
                0
            ]
            is None
        )


# --- counter-example: gate off admits the double run ------------------------------------------------------


def test_counterexample_gate_off_allows_concurrent_double_run(monkeypatch):
    _off(monkeypatch)
    runs = []
    for owner in ("A", "B"):  # two overlapping fires of the same job
        allowed, fence = jl.lease_gate("job-7", owner)
        if allowed and jl.commit_fenced("job-7", owner, fence):
            runs.append(owner)
    assert runs == [
        "A",
        "B",
    ]  # without the lease both fire — the double-run the fence exists to stop
