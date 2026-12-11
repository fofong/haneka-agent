"""Tests for the durable state-graph workflow engine (workflow_graph.py).

Schema validation, conditional routing, checkpointed crash-resume with zero side-effect
re-execution (the step_writes gate is ON by default), the RecoveryUncertain honest-failure
window, interrupt/resume human-in-the-loop, the CrewAI Flow-style declarative layer, and the
mandated bare-run counter-example (gate off -> recovery MUST replay).
"""

import pytest

import hermes_state_step_writes as sw
import workflow_graph as wg


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    db = home / "state.db"
    monkeypatch.setattr(wg, "_db_path", lambda: db)
    monkeypatch.setattr(sw, "_db_path", lambda: db)
    monkeypatch.delenv("HERMES_STEP_WRITES", raising=False)
    # Hermetic gate: the ambient config must not silently turn bookings off.
    import hermes_cli.config as cfg

    monkeypatch.setattr(cfg, "load_config", dict)
    yield


def _linear_graph(log):
    g = wg.StateGraph("t")
    for name in ("a", "b", "c"):
        g.add_node(name, lambda s, _n=name: log.append(_n) or {"last": _n})
    g.set_entry_point("a")
    g.add_edge("a", "b")
    g.add_edge("b", "c")
    g.add_edge("c", wg.END)
    return g.compile()


# --- schema ------------------------------------------------------------------------------------------


def test_linear_run_merges_state_in_order():
    log = []
    out = _linear_graph(log).invoke({"start": 1})
    assert log == ["a", "b", "c"]
    assert out == {"start": 1, "last": "c"}


def test_conditional_edge_routing():
    g = wg.StateGraph("route")
    g.add_node("check", lambda s: {"n": s["n"] + 1})
    g.add_node("big", lambda s: {"path": "big"})
    g.add_node("small", lambda s: {"path": "small"})
    g.set_entry_point("check")
    g.add_conditional_edges("check", lambda s: "big" if s["n"] > 5 else "small")
    g.add_edge("big", wg.END)
    g.add_edge("small", wg.END)
    graph = g.compile()
    assert graph.invoke({"n": 1})["path"] == "small"
    assert graph.invoke({"n": 9})["path"] == "big"


def test_router_unknown_target_raises():
    g = wg.StateGraph("bad")
    g.add_node("x", lambda s: {})
    g.set_entry_point("x")
    g.add_conditional_edges("x", lambda s: "ghost")
    with pytest.raises(wg.GraphError, match="unknown node"):
        g.compile().invoke({})


@pytest.mark.parametrize("case", ["no_entry", "unknown_target", "no_outgoing", "bad_entry"])
def test_compile_validation_rejects_bad_wiring(case):
    g = wg.StateGraph("bad")
    g.add_node("x", lambda s: {})
    g.add_node("y", lambda s: {})
    if case == "no_entry":
        g.add_edge("x", "y")
        g.add_edge("y", wg.END)
    elif case == "unknown_target":
        g.set_entry_point("x")
        g.add_edge("x", "ghost")
        g.add_edge("y", wg.END)
    elif case == "no_outgoing":
        g.set_entry_point("x")
        g.add_edge("x", "y")
    else:
        g.set_entry_point("ghost")
        g.add_edge("x", wg.END)
        g.add_edge("y", wg.END)
    with pytest.raises(wg.GraphError):
        g.compile()


def test_node_must_return_dict_or_none():
    def bad(s):
        return "nope"

    g = wg.StateGraph("types")
    g.add_node("x", bad)
    g.set_entry_point("x")
    g.add_edge("x", wg.END)
    with pytest.raises(wg.GraphError, match="dict or None"):
        g.compile().invoke({})


def test_state_must_be_json_serializable():
    g = wg.StateGraph("ser")
    g.add_node("x", lambda s: {})
    g.set_entry_point("x")
    g.add_edge("x", wg.END)
    with pytest.raises(wg.GraphError, match="JSON-serializable"):
        g.compile().invoke({"obj": object()})


def test_step_budget_stops_a_cycle():
    g = wg.StateGraph("loop")
    g.add_node("spin", lambda s: {})
    g.set_entry_point("spin")
    g.add_edge("spin", "spin")
    with pytest.raises(wg.GraphError, match="budget"):
        g.compile().invoke({}, max_steps=5)


# --- durable checkpoints ------------------------------------------------------------------------------


def test_checkpoint_rows_written_per_node():
    log = []
    _linear_graph(log).invoke({"start": 1}, checkpoint_id="ck-1")
    rows = wg.list_checkpoints("ck-1")
    assert [r["node"] for r in rows] == ["a", "b", "c"]
    assert [r["status"] for r in rows] == ["done", "done", "done"]
    assert rows[-1]["next_node"] == wg.END
    assert _linear_graph([]).state_at("ck-1") == {"start": 1, "last": "c"}


def test_state_at_unknown_is_none():
    assert _linear_graph([]).state_at("never-ran") is None


def test_crash_resume_replays_zero_completed_side_effects():
    ran = []

    def flaky(s):
        ran.append("b")
        if ran.count("b") == 1:
            raise RuntimeError("crash")
        return {"last": "b"}

    g = wg.StateGraph("crash")
    g.add_node("a", lambda s: ran.append("a") or {"last": "a"})
    g.add_node("b", flaky)
    g.set_entry_point("a")
    g.add_edge("a", "b")
    g.add_edge("b", wg.END)
    graph = g.compile()
    with pytest.raises(RuntimeError):
        graph.invoke({}, checkpoint_id="ck-crash")
    assert ran == ["a", "b"]
    out = graph.resume("ck-crash")
    assert ran == ["a", "b", "b"]  # node a never re-ran; only the failed node retried
    assert out["last"] == "b"


def test_reinvoke_with_same_checkpoint_continues():
    ran = []

    def b(s):
        if "b" not in ran:
            ran.append("b")
            raise RuntimeError("crash")
        ran.append("b2")
        return {"last": "b2"}

    g = wg.StateGraph("crash2")
    g.add_node("a", lambda s: ran.append("a") or {"last": "a"})
    g.add_node("b", b)
    g.set_entry_point("a")
    g.add_edge("a", "b")
    g.add_edge("b", wg.END)
    graph = g.compile()
    with pytest.raises(RuntimeError):
        graph.invoke({}, checkpoint_id="ck-2")
    out = graph.invoke({}, checkpoint_id="ck-2")  # same id: continues from the checkpoint
    assert ran == ["a", "b", "b2"]
    assert out["last"] == "b2"
    # Completing again is idempotent: the run already sits at END.
    assert graph.invoke({}, checkpoint_id="ck-2")["last"] == "b2"


def test_recovery_uncertain_when_booked_but_not_checkpointed(monkeypatch):
    ran = []
    g = wg.StateGraph("uncertain")
    g.add_node("a", lambda s: ran.append("a") or {})
    g.add_node("b", lambda s: ran.append("b") or {})
    g.set_entry_point("a")
    g.add_edge("a", "b")
    g.add_edge("b", wg.END)
    graph = g.compile()

    real_save = wg._save

    def crashy_save(checkpoint_id, step, node, *args, **kwargs):
        # The crash lands between the step booking (already durable) and the checkpoint row.
        if node == "b":
            raise RuntimeError("crash between booking and checkpoint")
        real_save(checkpoint_id, step, node, *args, **kwargs)

    monkeypatch.setattr(wg, "_save", crashy_save)
    with pytest.raises(RuntimeError):
        graph.invoke({}, checkpoint_id="ck-u")
    assert ran == ["a", "b"]  # b's side effect landed, its checkpoint did not
    monkeypatch.setattr(wg, "_save", real_save)
    with pytest.raises(wg.RecoveryUncertain):
        graph.resume("ck-u")  # honest refusal instead of guessing the node's output
    assert ran == ["a", "b"]  # and it did NOT re-run the side effect


def test_bare_run_gate_off_replays_the_uncheckpointed_step(monkeypatch):
    # Counter-example with detection power: with the gate off nothing is booked, so the same
    # crash window silently re-executes the side effect instead of refusing.
    monkeypatch.setenv("HERMES_STEP_WRITES", "0")
    ran = []
    g = wg.StateGraph("bare")
    g.add_node("a", lambda s: ran.append("a") or {})
    g.add_node("b", lambda s: ran.append("b") or {})
    g.set_entry_point("a")
    g.add_edge("a", "b")
    g.add_edge("b", wg.END)
    graph = g.compile()

    real_save = wg._save

    def crashy_save(checkpoint_id, step, node, *args, **kwargs):
        if node == "b":
            raise RuntimeError("crash between booking and checkpoint")
        real_save(checkpoint_id, step, node, *args, **kwargs)

    monkeypatch.setattr(wg, "_save", crashy_save)
    with pytest.raises(RuntimeError):
        graph.invoke({}, checkpoint_id="ck-bare")
    assert ran == ["a", "b"]
    monkeypatch.setattr(wg, "_save", real_save)
    graph.resume("ck-bare")
    assert ran == ["a", "b", "b"]  # gate off: the uncheckpointed step double-executes


# --- interrupt / human-in-the-loop ---------------------------------------------------------------------


def test_interrupt_parks_and_resume_delivers_value():
    seen = []

    def approve(s):
        answer = wg.interrupt("need approval")
        seen.append(answer)
        return {"answer": answer}

    g = wg.StateGraph("hitl")
    g.add_node("approve", approve)
    g.add_node("act", lambda s: {"done": s["answer"] == "yes"})
    g.set_entry_point("approve")
    g.add_edge("approve", "act")
    g.add_edge("act", wg.END)
    graph = g.compile()

    with pytest.raises(wg.GraphInterrupt) as exc:
        graph.invoke({}, checkpoint_id="ck-hitl")
    assert exc.value.payload == "need approval"
    assert graph.state_at("ck-hitl") == {}
    out = graph.resume("ck-hitl", "yes")
    assert seen == ["yes"]
    assert out["done"] is True


def test_invoke_on_interrupted_checkpoint_demands_resume():
    g = wg.StateGraph("hitl2")
    g.add_node("park", lambda s: wg.interrupt("stop"))
    g.set_entry_point("park")
    g.add_edge("park", wg.END)
    graph = g.compile()
    with pytest.raises(wg.GraphInterrupt):
        graph.invoke({}, checkpoint_id="ck-park")
    with pytest.raises(wg.GraphError, match="call resume"):
        graph.invoke({}, checkpoint_id="ck-park")


def test_second_interrupt_still_parks():
    def two_step(s):
        first = wg.interrupt("ask1")
        if s.get("phase") == "second":
            return {"got": first}
        return {"phase": "second"}

    g = wg.StateGraph("hitl3")
    g.add_node("n", two_step)
    g.set_entry_point("n")
    g.add_conditional_edges("n", lambda s: wg.END if s.get("got") else "n")
    graph = g.compile()
    with pytest.raises(wg.GraphInterrupt) as exc:
        graph.invoke({}, checkpoint_id="ck-two")
    assert exc.value.payload == "ask1"
    with pytest.raises(wg.GraphInterrupt) as exc2:
        graph.resume("ck-two", "v1")
    assert exc2.value.payload == "ask1"  # the resume value was consumed once, then re-parked


# --- CrewAI Flow-style declarative layer ----------------------------------------------------------------


def test_flow_decorators_build_and_run():
    calls = []

    class Pipeline:
        @wg.start
        def fetch(self, state):
            calls.append("fetch")
            return {"rows": 2}

        @wg.listen("fetch")
        def transform(self, state):
            calls.append("transform")
            return {"rows": state["rows"] * 2}

        @wg.listen("transform")
        def load(self, state):
            calls.append("load")
            return {"loaded": state["rows"]}

        def helper(self):  # unmarked methods are ordinary helpers
            return None

    graph = wg.build_flow(Pipeline(), name="pipeline")
    out = graph.invoke({})
    assert calls == ["fetch", "transform", "load"]
    assert out["loaded"] == 4


def test_flow_terminal_node_ends_the_flow():
    class Two:
        @wg.start
        def one(self, state):
            return {"x": 1}

        @wg.listen("one")
        def two(self, state):
            return {"x": 2}

    assert wg.build_flow(Two()).invoke({})["x"] == 2


@pytest.mark.parametrize("deco", ["none", "two"])
def test_flow_requires_exactly_one_start(deco):
    if deco == "none":
        class NoStart:
            def a(self, s):
                return {}
        target = NoStart
    else:
        class TwoStarts:
            @wg.start
            def a(self, s):
                return {}

            @wg.start
            def b(self, s):
                return {}
        target = TwoStarts
    with pytest.raises(wg.GraphError, match="exactly one @start"):
        wg.build_flow(target)
