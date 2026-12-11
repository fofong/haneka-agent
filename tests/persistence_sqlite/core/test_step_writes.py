"""Tests for task-level write idempotency (hermes_state_step_writes.py).

Deterministic task identity, book-before-checkpoint recording, recovery hit -> zero re-execution,
failed steps staying unbooked (retry by policy), the additive ``producer_version`` column, and the
mandated counter-example: with the gate off (bare-run mode) recovery MUST replay — the fixtures
have detection power.
"""

import pytest

import hermes_state_step_writes as sw


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setattr(sw, "_db_path", lambda: home / "state.db")
    monkeypatch.delenv("HERMES_STEP_WRITES", raising=False)
    yield


def _on(monkeypatch):
    monkeypatch.setenv("HERMES_STEP_WRITES", "1")


def _off(monkeypatch):
    monkeypatch.setenv("HERMES_STEP_WRITES", "0")


# --- gate -------------------------------------------------------------------------------------------


def test_default_on_with_explicit_off(monkeypatch):
    # The gate opened once workflow_graph booked through it; the bare-run baseline stays
    # reachable via config false or HERMES_STEP_WRITES=0. Hermetic: ambient config must not
    # decide the default.
    import hermes_cli.config as cfg

    monkeypatch.delenv("HERMES_STEP_WRITES", raising=False)
    monkeypatch.setattr(cfg, "load_config", dict)
    assert sw.step_writes_enabled() is True
    monkeypatch.setattr(cfg, "load_config", lambda: {"database": {"step_writes": False}})
    assert sw.step_writes_enabled() is False
    monkeypatch.setattr(cfg, "load_config", dict)
    monkeypatch.setenv("HERMES_STEP_WRITES", "0")
    assert sw.step_writes_enabled() is False
    monkeypatch.setattr(cfg, "load_config", lambda: {"database": {"step_writes": True}})
    monkeypatch.setenv("HERMES_STEP_WRITES", "1")
    assert sw.step_writes_enabled() is True
    assert sw.step_writes_enabled(config={}) is True
    assert sw.step_writes_enabled(config={"database": {"step_writes": False}}) is False


# --- identity ---------------------------------------------------------------------------------------


def test_task_id_is_deterministic():
    a = sw.derive_task_id("ck-1", "ns", 3, "nodeA")
    assert a == sw.derive_task_id("ck-1", "ns", 3, "nodeA")
    assert a != sw.derive_task_id("ck-1", "ns", 3, "nodeB")
    assert a != sw.derive_task_id("ck-2", "ns", 3, "nodeA")
    assert a != sw.derive_task_id("ck-1", "ns", 4, "nodeA")


# --- record / hit -----------------------------------------------------------------------------------


def test_record_then_hit():
    tid = sw.record_step_write("ck-1", "ns", 1, "nodeA", "ph1")
    assert sw.has_step_write(tid)
    assert sw.step_write_hit("ck-1", "ns", 1, "nodeA")
    assert not sw.step_write_hit("ck-1", "ns", 2, "nodeA")


def test_re_record_is_idempotent_first_write_wins():
    tid = sw.record_step_write("ck-1", "ns", 1, "nodeA", "ph1")
    first = sw.list_step_writes("ck-1")[0]["written_at"]
    tid2 = sw.record_step_write("ck-1", "ns", 1, "nodeA", "ph-different")
    rows = sw.list_step_writes("ck-1")
    assert tid2 == tid and len(rows) == 1
    assert rows[0]["written_at"] == first  # the original booking survives the re-record


def test_list_ordered_by_step():
    for step in (2, 1, 3):
        sw.record_step_write("ck-9", "ns", step, "n", "p")
    assert [r["step"] for r in sw.list_step_writes("ck-9")] == [1, 2, 3]


def test_producer_version_column_is_additive():
    sw.record_step_write("ck-1", "ns", 1, "n", "p", producer_version="hasu/0.1")
    row = sw.list_step_writes("ck-1")[0]
    assert row["producer_version"] == "hasu/0.1"


# --- run_step: recovery skips booked steps ------------------------------------------------------------


def test_recovery_skips_booked_step(monkeypatch):
    _on(monkeypatch)
    effects = []

    def step():
        effects.append("ran")
        return "value"

    out = sw.run_step(
        checkpoint_id="ck-A", ns="ns", step=1, node="n1", payload_hash="p", run=step
    )
    assert out == "value" and effects == ["ran"]
    # "Crash", resume: the same coordinates hit the booked write and never re-run.
    out2 = sw.run_step(
        checkpoint_id="ck-A", ns="ns", step=1, node="n1", payload_hash="p", run=step
    )
    assert out2 is sw.SKIPPED and effects == ["ran"]


def test_failed_step_stays_unbooked_for_retry(monkeypatch):
    _on(monkeypatch)
    attempts = []

    def flaky():
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("transient")
        return "second-wins"

    with pytest.raises(RuntimeError):
        sw.run_step(
            checkpoint_id="ck-B", ns="ns", step=1, node="n", payload_hash="p", run=flaky
        )
    assert not sw.step_write_hit("ck-B", "ns", 1, "n")  # failure books nothing
    out = sw.run_step(
        checkpoint_id="ck-B", ns="ns", step=1, node="n", payload_hash="p", run=flaky
    )
    assert out == "second-wins" and len(attempts) == 2


def test_mixed_resume_only_reruns_the_gap(monkeypatch):
    _on(monkeypatch)
    ran = []
    for step in (1, 2):
        sw.run_step(
            checkpoint_id="ck-C",
            ns="ns",
            step=step,
            node="n",
            payload_hash="p",
            run=lambda s=step: ran.append(s),
        )
    # Crash after step 2; resume walks 1..3 — only the unbooked step 3 executes.
    for step in (1, 2, 3):
        sw.run_step(
            checkpoint_id="ck-C",
            ns="ns",
            step=step,
            node="n",
            payload_hash="p",
            run=lambda s=step: ran.append(s),
        )
    assert ran == [1, 2, 3]


# --- counter-example: bare-run mode must replay ---------------------------------------------------------


def test_counterexample_gate_off_replays_completed_steps(monkeypatch):
    _off(monkeypatch)
    ran = []
    for _attempt in range(2):  # two "runs" of the same checkpoint
        for step in (1, 2):
            sw.run_step(
                checkpoint_id="ck-D",
                ns="ns",
                step=step,
                node="n",
                payload_hash="p",
                run=lambda s=step: ran.append(s),
            )
    assert ran == [1, 2, 1, 2]  # without step_writes the completed steps double-execute
