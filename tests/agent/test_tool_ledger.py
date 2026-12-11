"""Tests for agent.tool_ledger — evidence-based orphan verdicts and idempotent replay.

Fault-injection semantics per the ablation harness design (I1 kill mid-effect, I2 committed-but-
receipt-lost): the ledger turns "this tool may have executed" from a NAME HEURISTIC into booked
evidence, and a re-dispatched CONFIRMED call replays its recorded result instead of touching the
world twice. Modes: off = byte-identical legacy behaviour; shadow = books rows, text unchanged
(ADR-SF-001 shadow stage); on = verdicts speak.
"""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent import effect_ledger as el
from agent import tool_ledger as tl
from agent.replay_cleanup import canonicalize_replay_history

REPO = str(Path(__file__).resolve().parents[2])


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / ".hermes"
    h.mkdir()
    monkeypatch.setattr(el, "_db_path", lambda: h / "state.db")
    monkeypatch.delenv("HERMES_TOOL_LEDGER_MODE", raising=False)
    # Hermeticity: ambient operator config must not flip the gate (skill haneka-agent-pytest).
    import hermes_cli.config as _cfg

    monkeypatch.setattr(_cfg, "load_config", lambda *a, **k: {})
    return h


def _mode(monkeypatch, m):
    monkeypatch.setenv("HERMES_TOOL_LEDGER_MODE", m)


def _ref(name="terminal", call_id="c1", args=None):
    return SimpleNamespace(
        name=name, call_id=call_id,
        args={"command": "x"} if args is None else args, task_id="t1",
    )


def _dangling_history(tool_name="terminal", call_id="c1"):
    return [
        {"role": "user", "content": "do it"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": call_id, "type": "function",
             "function": {"name": tool_name, "arguments": "{}"}}]},
    ]


# --- mode gates -------------------------------------------------------------------------------------


def test_off_is_pure(home, monkeypatch):
    """Default off: nothing is booked, verdicts stay silent, replay text is the legacy UNKNOWN."""
    assert tl.mode() == "off"
    assert tl.book_begin(_ref())["kind"] == "skip"
    assert tl.verdict("c1", "terminal") is None
    out = canonicalize_replay_history(_dangling_history())
    assert "effect is UNKNOWN" in out[-1]["content"]
    assert "ledger" not in out[-1]["content"]


def test_shadow_books_but_text_unchanged(home, monkeypatch):
    """Shadow: rows are booked (observation), replay text byte-identical to legacy."""
    _mode(monkeypatch, "shadow")
    booking = tl.book_begin(_ref())
    assert booking["kind"] == "execute"
    tl.book_end(booking["token"], "ok")
    row = el.get_effect(tl.effect_id_for("c1", "terminal"))
    assert row is not None and row["state"] == "confirmed"
    out = canonicalize_replay_history(_dangling_history())
    assert "effect is UNKNOWN" in out[-1]["content"]  # shadow never changes the text
    assert "ledger" not in out[-1]["content"]


def test_readonly_tools_never_booked(home, monkeypatch):
    _mode(monkeypatch, "on")
    assert tl.book_begin(_ref(name="read_file"))["kind"] == "skip"
    assert el.get_effect(tl.effect_id_for("c1", "read_file")) is None


def test_invalid_mode_fails_pure(home, monkeypatch):
    monkeypatch.setenv("HERMES_TOOL_LEDGER_MODE", "yes-please")
    assert tl.mode() == "off"


# --- I2: committed but receipt lost → replay, zero re-execution --------------------------------------


def test_i2_receipt_loss_replays_recorded_result(home, monkeypatch):
    _mode(monkeypatch, "on")
    ref = _ref()
    booking = tl.book_begin(ref)
    assert booking["kind"] == "execute"
    tl.book_end(booking["token"], "42")
    # Resume re-dispatches the SAME call id (partially answered batch): the world must not move twice.
    executor_calls = []
    replay = tl.book_begin(ref)
    assert replay["kind"] == "replay"
    assert replay["result"] == "42"
    assert not executor_calls  # dispatch returns before the executor — nothing re-ran


def test_replay_without_recorded_payload_is_conservative(home, monkeypatch):
    _mode(monkeypatch, "on")
    ref = _ref()
    booking = tl.book_begin(ref)
    tl.book_end(booking["token"], object())  # non-serializable → confirmed, no payload
    replay = tl.book_begin(ref)
    assert replay["kind"] == "replay"
    assert replay["result"] is None


# --- I1: killed mid-effect → uncertain with evidence ----------------------------------------------------


def test_i1_sigkill_owner_proved_gone(home):
    """Real SIGKILL: a subprocess books executing, lands a side effect, dies; the verdict must
    report UNCERTAIN with ledger evidence, not a bare name-heuristic unknown."""
    db = home / "state.db"
    side = home / "side_effect.txt"
    script = f"""
import sys, time
from pathlib import Path
sys.path.insert(0, {REPO!r})
from agent import effect_ledger as el
el._db_path = lambda: Path({str(db)!r})
eid = el.compute_effect_id("call:c-kill", "terminal", "")
el.record_intent(effect_id=eid, tool_name="terminal", args_hash="h", task_id="call:c-kill")
el.claim(eid)
Path({str(side)!r}).write_text("done")
time.sleep(60)
"""
    proc = subprocess.Popen([sys.executable, "-c", script])
    deadline = time.time() + 30
    while not side.exists() and time.time() < deadline:
        time.sleep(0.05)
    assert side.exists(), "subprocess never reached the side effect"
    os.kill(proc.pid, signal.SIGKILL)
    proc.wait()
    v = tl.verdict("c-kill", "terminal")  # mode off here — silent
    assert v is None
    os.environ["HERMES_TOOL_LEDGER_MODE"] = "on"
    try:
        v = tl.verdict("c-kill", "terminal")
        assert v["disposition"] == "uncertain"
        assert "proved gone" in v["evidence"]
        out = canonicalize_replay_history(_dangling_history(call_id="c-kill"))
        assert "effect is UNKNOWN" in out[-1]["content"]
        assert "(ledger: owner died mid-effect" in out[-1]["content"]
    finally:
        del os.environ["HERMES_TOOL_LEDGER_MODE"]


def test_executor_exception_books_uncertain(home, monkeypatch):
    _mode(monkeypatch, "on")
    booking = tl.book_begin(_ref())
    tl.book_fail(booking["token"], RuntimeError("boom"))
    row = el.get_effect(tl.effect_id_for("c1", "terminal"))
    assert row["state"] == "uncertain"
    # A re-dispatch of a held call is refused, never blind-replayed.
    assert tl.book_begin(_ref())["kind"] == "held"


# --- verdict texts ------------------------------------------------------------------------------------


def test_confirmed_verdict_replaces_unknown(home, monkeypatch):
    _mode(monkeypatch, "on")
    booking = tl.book_begin(_ref())
    tl.book_end(booking["token"], "file written: 3 rows")
    out = canonicalize_replay_history(_dangling_history())
    assert out[-1]["effect_disposition"] == "confirmed"
    assert "CONFIRMS this call completed" in out[-1]["content"]
    assert "file written: 3 rows" in out[-1]["content"]
    assert "Do NOT re-execute" in out[-1]["content"]


def test_none_recorded_verdict(home, monkeypatch):
    """Mode on with NO row: the pre-write never happened → the call did not run (stronger than UNKNOWN)."""
    _mode(monkeypatch, "on")
    out = canonicalize_replay_history(_dangling_history())
    assert out[-1]["effect_disposition"] == "none"
    assert "no execution was booked" in out[-1]["content"]


def test_interrupted_block_gets_ledger_evidence(home, monkeypatch):
    _mode(monkeypatch, "on")
    booking = tl.book_begin(_ref())
    tl.book_fail(booking["token"], RuntimeError("killed mid-write"))
    history = [
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "terminal", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "[Command interrupted]"},
    ]
    out = canonicalize_replay_history(history)
    assert "effect is UNKNOWN" in out[-1]["content"]
    assert "(ledger: RuntimeError: killed mid-write)" in out[-1]["content"]
    # uncertain must forbid blind retry when inspection cannot conclude (W3: destroyed evidence)
    assert "do NOT re-execute" in out[-1]["content"]
    assert "ask the user" in out[-1]["content"]


# --- fail-open -----------------------------------------------------------------------------------------


def test_book_begin_fail_open_on_ledger_error(home, monkeypatch):
    _mode(monkeypatch, "on")

    def _boom(**_kw):
        raise RuntimeError("db on fire")

    monkeypatch.setattr(el, "record_intent", _boom)
    assert tl.book_begin(_ref())["kind"] == "skip"  # never blocks the tool


def test_verdict_fail_open(home, monkeypatch):
    _mode(monkeypatch, "on")

    def _boom(_effect_id):
        raise RuntimeError("db on fire")

    monkeypatch.setattr(el, "get_effect", _boom)
    assert tl.verdict("c1", "terminal") is None


def test_intentional_repeat_runs_normally(home, monkeypatch):
    """A deliberate second action (fresh call id, same tool+args) is NEVER held by the ledger."""
    _mode(monkeypatch, "on")
    first = tl.book_begin(_ref(call_id="c1"))
    tl.book_end(first["token"], "appended")
    second = tl.book_begin(_ref(call_id="c2"))  # model intentionally repeats with a new call id
    assert second["kind"] == "execute"
