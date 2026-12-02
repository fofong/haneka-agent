"""Tests for the durable tool-level effect ledger (agent/effect_ledger.py).

State machine (intent -> executing -> confirmed/uncertain/paused), idempotent replay of a
CONFIRMED effect, UNCERTAIN never blind-replayed, the mandated "external world moved but the
success receipt was lost" fixture, exact-pause-identity lifting (cron/scheduler_authority
semantics), dead-owner sweep without retries, fenced zombie-commit rejection, and the mandated
counter-example: with the ledger gate off the same fixtures must REPLAY (proving detection power).
"""

import json
import sqlite3
import time

import pytest

from agent import effect_ledger as el


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    """Isolated state.db per test + the ledger gate explicitly pinned per test."""
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setattr(el, "_db_path", lambda: home / "state.db")
    monkeypatch.delenv("HERMES_EFFECT_LEDGER", raising=False)
    yield


def _on(monkeypatch):
    monkeypatch.setenv("HERMES_EFFECT_LEDGER", "1")


def _off(monkeypatch):
    monkeypatch.setenv("HERMES_EFFECT_LEDGER", "0")


def _row(effect_id):
    return el.get_effect(effect_id)


def _guard(task_id, tool, args, execute, verify=None):
    return el.run_guarded(
        task_id=task_id, tool_name=tool, args=args, execute=execute, verify=verify
    )


# --- gate -----------------------------------------------------------------------------------------


def test_default_off(monkeypatch):
    assert el.ledger_enabled() is False
    assert el.ledger_enabled(config={}) is False
    assert el.ledger_enabled(config={"agent": {"effect_ledger": "on"}}) is True


def test_env_overrides_config(monkeypatch):
    monkeypatch.setenv("HERMES_EFFECT_LEDGER", "true")
    assert el.ledger_enabled() is True


# --- happy path + idempotent replay -----------------------------------------------------------------


def test_confirmed_effect_replays_zero(monkeypatch):
    _on(monkeypatch)
    calls = []
    out = _guard(
        "task-1", "send_email", {"to": "x@y.z"}, lambda: calls.append(1) or "sent"
    )
    assert out == "sent" and len(calls) == 1
    # Re-entry of the same logical step: idempotent hit, world untouched, stored result returned.
    out2 = _guard(
        "task-1", "send_email", {"to": "x@y.z"}, lambda: calls.append(1) or "other"
    )
    assert out2 == "sent" and len(calls) == 1


def test_different_args_are_different_effects(monkeypatch):
    _on(monkeypatch)
    calls = []
    _guard("task-1", "send_email", {"n": 1}, lambda: calls.append(1))
    _guard("task-1", "send_email", {"n": 2}, lambda: calls.append(1))
    assert len(calls) == 2


# --- UNCERTAIN: reconcile, never blind-replay -------------------------------------------------------


def test_executor_crash_books_uncertain_and_blocks_replay(monkeypatch):
    _on(monkeypatch)
    calls = []

    def boom():
        calls.append(1)
        raise RuntimeError("connection lost mid-call")

    with pytest.raises(RuntimeError):
        _guard("task-2", "charge_card", {"amt": 10}, boom)
    eid = el.compute_effect_id("task-2", "charge_card", el.hash_args({"amt": 10}))
    assert _row(eid)["state"] == "uncertain"
    # A blind retry must NOT re-execute the side effect.
    with pytest.raises(el.EffectHeld) as held:
        _guard("task-2", "charge_card", {"amt": 10}, lambda: calls.append(1))
    assert held.value.decision == "hold_uncertain"
    assert len(calls) == 1


def test_reconcile_uncertain_to_confirmed_then_skip(monkeypatch):
    _on(monkeypatch)
    calls = []

    def boom():
        calls.append(1)
        raise TimeoutError("no receipt")

    with pytest.raises(TimeoutError):
        _guard("task-3", "charge_card", {"amt": 5}, boom)
    eid = el.compute_effect_id("task-3", "charge_card", el.hash_args({"amt": 5}))
    assert el.reconcile(eid, verified=True, receipt="provider-log#42") == "confirmed"
    assert _row(eid)["receipt"] == "provider-log#42"
    _guard("task-3", "charge_card", {"amt": 5}, lambda: calls.append(1))
    assert len(calls) == 1  # confirmed hit: zero re-execution


def test_unverifiable_uncertain_pauses_and_identity_gates_lift(monkeypatch):
    _on(monkeypatch)
    eid = el.compute_effect_id("task-4", "unknown_mcp_tool", "h")
    assert (
        el.record_intent(effect_id=eid, tool_name="unknown_mcp_tool", args_hash="h")
        == "execute"
    )
    fence = el.claim(eid)
    assert el.mark_uncertain(eid, fence, error="probe unreachable")
    assert el.reconcile(eid, verified=False) == "paused"
    row = _row(eid)
    assert row["state"] == "paused"
    # A forged/unrelated pause identity never lifts it (scheduler_authority exact-match stance).
    assert (
        el.reconcile(eid, verified=True, pause_identity='{"bogus": 1}')
        == "paused_identity_mismatch"
    )
    assert _row(eid)["state"] == "paused"
    assert (
        el.reconcile(eid, verified=True, pause_identity=row["pause_identity"])
        == "confirmed"
    )


def test_confirmed_is_immutable(monkeypatch):
    _on(monkeypatch)
    eid = el.compute_effect_id("task-5", "t", "h")
    el.record_intent(effect_id=eid, tool_name="t", args_hash="h")
    fence = el.claim(eid)
    el.mark_confirmed(eid, fence)
    assert (
        el.reconcile(eid, verified=False) == "confirmed"
    )  # cannot demote a terminal state
    assert _row(eid)["state"] == "confirmed"


# --- fencing ----------------------------------------------------------------------------------------


def test_zombie_fenced_commit_rejected(monkeypatch):
    _on(monkeypatch)
    eid = el.compute_effect_id("task-6", "t", "h")
    el.record_intent(effect_id=eid, tool_name="t", args_hash="h")
    stale_fence = el.claim(eid)
    # Simulate the takeover a lease-expiry successor performs: fence bumps, row re-claimable.
    with el._DB_LOCK, el._transaction() as conn:
        conn.execute(
            "UPDATE effect_ledger SET state='intent', fence_token=fence_token+1, owner_pid=NULL "
            "WHERE effect_id=?",
            (eid,),
        )
    new_fence = el.claim(eid)
    assert new_fence > stale_fence  # every takeover strictly bumps the fence
    assert (
        el.mark_confirmed(eid, stale_fence, receipt="zombie") is False
    )  # zombie refused
    assert _row(eid)["state"] == "executing"
    assert el.mark_confirmed(eid, new_fence) is True


def test_in_flight_owner_blocks_second_claim(monkeypatch):
    _on(monkeypatch)
    args = {"h": 1}
    eid = el.compute_effect_id("task-7", "t", el.hash_args(args))
    el.record_intent(effect_id=eid, tool_name="t", args_hash=el.hash_args(args))
    el.claim(eid)  # this process owns it, lease live
    assert (
        el.record_intent(effect_id=eid, tool_name="t", args_hash=el.hash_args(args))
        == "in_flight"
    )
    with pytest.raises(el.EffectHeld) as held:
        _guard("task-7", "t", args, lambda: "never")
    assert held.value.decision == "in_flight"


# --- dead-owner sweep: uncertain, no retries ----------------------------------------------------------


def test_dead_owner_swept_to_uncertain_not_replayed(monkeypatch):
    _on(monkeypatch)
    calls = []
    args = {"h": 1}
    eid = el.compute_effect_id("task-8", "t", el.hash_args(args))
    el.record_intent(effect_id=eid, tool_name="t", args_hash=el.hash_args(args))
    el.claim(eid)
    monkeypatch.setattr(
        el, "_owner_alive", lambda pid, started: False
    )  # owner proved gone
    assert el.sweep_dead_owners() == 1
    assert _row(eid)["state"] == "uncertain"
    with pytest.raises(el.EffectHeld):
        _guard("task-8", "t", args, lambda: calls.append(1))
    assert calls == []  # the sweep books, it does not re-fire


def test_live_owner_never_swept(monkeypatch):
    _on(monkeypatch)
    eid = el.compute_effect_id("task-9", "t", "h")
    el.record_intent(effect_id=eid, tool_name="t", args_hash="h")
    el.claim(eid)
    assert el.sweep_dead_owners() == 0
    assert _row(eid)["state"] == "executing"


# --- mandated fixture: external success, receipt lost --------------------------------------------------


def test_external_success_with_lost_receipt(monkeypatch):
    """The v1.2-mandated case: the world moved, our success receipt never arrived. Local state
    alone must NOT be the proof — reconciliation against an external probe confirms it, and the
    effect is never executed a second time."""
    _on(monkeypatch)
    world = {"emails_sent": 0}

    def send_then_die():
        world["emails_sent"] += 1  # the external effect lands...
        raise ConnectionResetError("ack lost")  # ...but the receipt never returns

    with pytest.raises(ConnectionResetError):
        _guard("task-ext", "send_email", {"id": "e1"}, send_then_die)
    eid = el.compute_effect_id("task-ext", "send_email", el.hash_args({"id": "e1"}))
    assert _row(eid)["state"] == "uncertain"
    assert world["emails_sent"] == 1
    # Independent probe (provider outbox) proves the send: reconcile CONFIRMS, zero re-execution.
    assert el.reconcile(eid, verified=True, receipt="outbox#e1") == "confirmed"
    out = _guard(
        "task-ext",
        "send_email",
        {"id": "e1"},
        lambda: world.__setitem__("emails_sent", 99),
    )
    assert out is None  # confirmed hit without a stored payload
    assert world["emails_sent"] == 1  # exactly one external effect, ever


# --- verification failure ------------------------------------------------------------------------------


def test_failed_verification_books_uncertain(monkeypatch):
    _on(monkeypatch)
    with pytest.raises(el.EffectHeld) as held:
        _guard(
            "task-v", "deploy", {"v": 1}, lambda: "ok", verify=lambda r: r == "not-ok"
        )
    assert held.value.decision == "hold_uncertain"
    eid = el.compute_effect_id("task-v", "deploy", el.hash_args({"v": 1}))
    assert _row(eid)["state"] == "uncertain"


# --- counter-example: gate off must replay (detection power) ------------------------------------------


def test_counterexample_gate_off_replays_every_time(monkeypatch):
    _off(monkeypatch)
    world = {"sent": 0}
    for _ in range(3):
        _guard(
            "task-ce",
            "send_email",
            {"id": "e9"},
            lambda: world.__setitem__("sent", world["sent"] + 1),
        )
    assert (
        world["sent"] == 3
    )  # bare-run baseline: without the ledger the side effect triples
    # ...and the same fixture with the gate ON stays at exactly 1 (checked by the replay test above).


def test_hash_args_stable_across_key_order():
    assert el.hash_args({"a": 1, "b": 2}) == el.hash_args({"b": 2, "a": 1})
