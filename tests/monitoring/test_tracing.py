"""Tests for request-level tracing (agent/monitoring/tracing.py).

Inertness without a subscriber (the opt-in gate), OTel-shaped ids, real parent/child nesting,
worker-thread parenting through the agent binding, error status, content-free attribute
cleaning, and the operator kill switch. No OTel SDK needed — records are checked at the emitter.
"""

import threading

import pytest

from agent.monitoring import tracing
from agent.monitoring.emitter import MonitoringEmitter


@pytest.fixture
def capture(monkeypatch):
    """An active emitter whose batches land in a list instead of a dispatcher thread."""
    records = []
    emitter = MonitoringEmitter(enabled=True)
    monkeypatch.setattr(tracing, "get_emitter", lambda: emitter)
    monkeypatch.setattr(tracing, "emit", lambda ev: records.append(ev))
    monkeypatch.delenv("HERMES_TRACE", raising=False)
    return records


class _Agent:
    pass


def _names(records):
    return [r["name"] for r in records]


# --- gate -----------------------------------------------------------------------------------------------


def test_inert_without_subscriber(monkeypatch):
    monkeypatch.delenv("HERMES_TRACE", raising=False)
    monkeypatch.setattr(tracing, "get_emitter", lambda: MonitoringEmitter(enabled=False))
    monkeypatch.setattr(tracing, "emit", lambda ev: pytest.fail("must not emit while inert"))
    ran = []
    with tracing.trace_span("x") as ref:
        assert ref is None
        ran.append(1)
    assert ran == [1]
    assert tracing.start_turn_trace(_Agent()) is None
    tracing.end_turn_trace(_Agent(), None)  # tolerates the inert handle


def test_kill_switch_config(monkeypatch, capture):
    import hermes_cli.config as cfg

    monkeypatch.setattr(cfg, "load_config", lambda: {"monitoring": {"trace": {"enabled": False}}})
    with tracing.trace_span("x") as ref:
        assert ref is None
    assert capture == []


def test_env_override_beats_config(monkeypatch, capture):
    import hermes_cli.config as cfg

    monkeypatch.setattr(cfg, "load_config", lambda: {"monitoring": {"trace": {"enabled": False}}})
    monkeypatch.setenv("HERMES_TRACE", "1")
    with tracing.trace_span("x"):
        pass
    assert _names(capture) == ["x"]


# --- span shape and nesting ------------------------------------------------------------------------------


def test_span_record_shape(capture):
    with tracing.trace_span("tool.call", attrs={"tool": "terminal"}) as ref:
        assert ref is not None
    (rec,) = capture
    assert rec["event"] == "trace_span"
    assert rec["name"] == "tool.call"
    assert len(rec["trace_id"]) == 32 and len(rec["span_id"]) == 16
    int(rec["trace_id"], 16) and int(rec["span_id"], 16)  # OTel-shaped hex
    assert rec["parent_span_id"] == ""
    assert rec["status"] == "ok" and rec["error_type"] == ""
    assert rec["duration_ms"] >= 0 and rec["start_ns"] > 0
    assert rec["attrs"] == {"tool": "terminal"}


def test_nested_spans_share_trace_and_parent(capture):
    with tracing.trace_span("agent.turn") as outer:
        with tracing.trace_span("llm.call"):
            pass
    # Spans are emitted on exit: the inner one lands first.
    assert [r["name"] for r in capture] == ["llm.call", "agent.turn"]
    llm, turn = capture
    assert llm["parent_span_id"] == outer.span_id
    assert llm["trace_id"] == outer.trace_id
    assert turn["parent_span_id"] == "" and turn["trace_id"] == outer.trace_id


def test_error_marks_status_and_propagates(capture):
    with pytest.raises(ValueError):
        with tracing.trace_span("boom"):
            raise ValueError("nope")
    (rec,) = capture
    assert rec["status"] == "error" and rec["error_type"] == "ValueError"


def test_attrs_are_scalar_bounded_and_capped(capture):
    big = "x" * 500
    with tracing.trace_span("a", attrs={"big": big, "obj": object(), "n": 3, "b": True}):
        pass
    attrs = capture[0]["attrs"]
    assert attrs["big"] == "x" * 120
    assert "obj" not in attrs
    assert attrs["n"] == 3 and attrs["b"] is True


# --- turn bracket + seams --------------------------------------------------------------------------------


def test_turn_trace_binds_agent_and_restores(capture):
    agent = _Agent()
    handle = tracing.start_turn_trace(agent)
    assert handle is not None
    assert agent._monitoring_trace is not None
    inner_ref = tracing.current_trace()
    assert inner_ref.span_id == handle[1].span_id
    tracing.end_turn_trace(agent, handle, outcome="success")
    assert not hasattr(agent, "_monitoring_trace")
    assert tracing.current_trace() is None
    (rec,) = capture
    assert rec["name"] == "agent.turn" and rec["attrs"] == {"outcome": "success"}


def test_traced_call_nests_under_turn(capture):
    agent = _Agent()

    @tracing.traced_call("tool.call", attrs_of=lambda agent, **kw: {"tool": kw.get("fn", "")})
    def seam(agent, *, fn):
        return "done"

    handle = tracing.start_turn_trace(agent)
    turn_ref = handle[1]
    assert seam(agent, fn="terminal") == "done"
    tracing.end_turn_trace(agent, handle)
    tool = next(r for r in capture if r["name"] == "tool.call")
    assert tool["parent_span_id"] == turn_ref.span_id
    assert tool["attrs"] == {"tool": "terminal"}


def test_traced_call_parents_from_agent_on_worker_thread(capture):
    # Parallel tools run on worker threads where the contextvar is empty; the agent binding
    # must still parent their spans under the turn.
    agent = _Agent()

    @tracing.traced_call("tool.call")
    def seam(agent):
        return "done"

    handle = tracing.start_turn_trace(agent)
    turn_ref = handle[1]
    out = {}
    worker = threading.Thread(target=lambda: out.update(value=seam(agent)))
    worker.start()
    worker.join()
    tracing.end_turn_trace(agent, handle)
    assert out["value"] == "done"
    tool = next(r for r in capture if r["name"] == "tool.call")
    assert tool["parent_span_id"] == turn_ref.span_id
    assert tool["trace_id"] == turn_ref.trace_id


def test_traced_call_attrs_failure_degrades_to_empty(capture):
    agent = _Agent()

    @tracing.traced_call("x", attrs_of=lambda *a, **k: 1 / 0)
    def seam(agent):
        return "still-runs"

    assert seam(agent) == "still-runs"
    (rec,) = capture
    assert rec["attrs"] == {}
