"""Declarative state-graph workflows with durable checkpoints — LangGraph's graph + checkpointer
semantics and CrewAI Flow's declarative triggers, on the repo's own ledgers.

A graph is nodes (``state -> partial update`` callables) wired by fixed and conditional edges.
``compile().invoke(state, checkpoint_id=...)`` runs nodes until ``END``, checkpointing the merged
state after every node into the pure-additive ``graph_checkpoints`` table and booking every
landed step through ``hermes_state_step_writes`` (book-before-checkpoint), so a resumed run
replays zero completed side effects. ``resume(checkpoint_id, value=...)`` walks a crashed or
interrupted run forward: a node that calls :func:`interrupt` parks the run (the
human-in-the-loop primitive) and the resume value is delivered when that node re-executes.

Honest limits, mirroring the step_writes contract: the window between a step booking and its
checkpoint row is at-least-once — a crash there raises :class:`RecoveryUncertain` rather than
guessing the node's output. With ``database.step_writes`` off the engine runs bare: recovery
re-executes completed steps (the baseline the idempotency fixtures compare against). Node
functions must be deterministic given the state and return a JSON-serializable partial update;
routers must be pure.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
import time
import uuid
from contextvars import ContextVar
from typing import Any, Callable, Optional

import hermes_state_step_writes as _step_writes
from hermes_cli.sqlite_util import open_db, transaction
from hermes_constants import get_process_hermes_home

logger = logging.getLogger(__name__)

END = "__end__"
_DB_LOCK = threading.Lock()

State = dict[str, Any]
NodeFn = Callable[[State], Optional[State]]
Router = Callable[[State], str]


class GraphError(Exception):
    """Schema or usage error: bad wiring, unknown checkpoint, non-dict node output."""


class RecoveryUncertain(GraphError):
    """A step booked its write but never checkpointed (crash between the two). The node's side
    effect landed but its output is lost — reconcile explicitly, never silently re-run."""


class InterruptSignal(Exception):
    """Internal signal raised by :func:`interrupt`; callers see :class:`GraphInterrupt`."""

    def __init__(self, payload: Any = None):
        super().__init__(repr(payload))
        self.payload = payload


class GraphInterrupt(Exception):
    """Raised out of ``invoke``/``resume`` when a node calls :func:`interrupt`."""

    def __init__(self, checkpoint_id: str, step: int, node: str, payload: Any = None):
        super().__init__(f"checkpoint {checkpoint_id} interrupted at step {step} node {node!r}")
        self.checkpoint_id, self.step, self.node, self.payload = checkpoint_id, step, node, payload


_NO_RESUME = object()
_resume_value: ContextVar[Any] = ContextVar("workflow_resume_value", default=_NO_RESUME)


def interrupt(payload: Any = None) -> Any:
    """Park the run inside a node; on ``resume(checkpoint_id, value=...)`` the node re-executes
    and this call returns ``value`` instead of raising. Code before this call re-runs on resume —
    keep side effects behind ``step_writes``-booked steps or after the interrupt."""
    value = _resume_value.get()
    if value is not _NO_RESUME:
        return value
    raise InterruptSignal(payload)


# --- checkpoint store (pure-additive table, same idiom as step_writes) --------------------------------


def _db_path():
    return get_process_hermes_home() / "state.db"


def _connect() -> sqlite3.Connection:
    return open_db(
        _db_path(),
        db_label="state.db (graph_checkpoints)",
        busy_timeout_ms=10_000,
        initialize=_initialize_schema,
    )


def _transaction():
    return transaction(_connect())


def _initialize_schema(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS graph_checkpoints (
            checkpoint_id TEXT NOT NULL,
            step INTEGER NOT NULL,
            node TEXT NOT NULL,
            next_node TEXT NOT NULL,
            state_json TEXT NOT NULL,
            status TEXT NOT NULL,
            interrupt_json TEXT,
            ts REAL NOT NULL,
            PRIMARY KEY (checkpoint_id, step)
        )""")


def _canonical(state: State) -> str:
    try:
        return json.dumps(state, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise GraphError(f"graph state must be JSON-serializable: {exc}") from exc


def _payload_hash(state: State) -> str:
    return hashlib.sha256(_canonical(state).encode("utf-8", "replace")).hexdigest()[:24]


def _save(
    checkpoint_id: str, step: int, node: str, next_node: str,
    state: State, status: str, interrupt_payload: Any = None,
) -> None:
    interrupt_json = None if interrupt_payload is None else json.dumps(interrupt_payload, default=str)
    with _DB_LOCK, _transaction() as conn:
        # INSERT OR REPLACE: a resumed node re-writes its own row (interrupted -> done).
        conn.execute(
            """INSERT OR REPLACE INTO graph_checkpoints
               (checkpoint_id, step, node, next_node, state_json, status, interrupt_json, ts)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (checkpoint_id, step, node, next_node, _canonical(state), status, interrupt_json, time.time()),
        )


def _last_checkpoint(checkpoint_id: str) -> Optional[dict[str, Any]]:
    with _DB_LOCK, _transaction() as conn:
        row = conn.execute(
            "SELECT * FROM graph_checkpoints WHERE checkpoint_id=? ORDER BY step DESC LIMIT 1",
            (checkpoint_id,),
        ).fetchone()
        return dict(row) if row else None


def list_checkpoints(checkpoint_id: str) -> list[dict[str, Any]]:
    """Every checkpoint row of a run, ordered by step (audit view)."""
    with _DB_LOCK, _transaction() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM graph_checkpoints WHERE checkpoint_id=? ORDER BY step", (checkpoint_id,)
        ).fetchall()]


# --- graph schema --------------------------------------------------------------------------------------


class StateGraph:
    """Builder: nodes + fixed/conditional edges + entry point, then :meth:`compile`."""

    def __init__(self, name: str = "graph"):
        self.name = name
        self._nodes: dict[str, NodeFn] = {}
        self._edges: dict[str, str] = {}
        self._routers: dict[str, Router] = {}
        self._entry: Optional[str] = None

    def add_node(self, name: str, fn: Optional[NodeFn] = None):
        if fn is None:  # decorator form: @g.add_node("x")
            def deco(inner: NodeFn) -> NodeFn:
                self.add_node(name, inner)
                return inner
            return deco
        if name == END or name in self._nodes:
            raise GraphError(f"node {name!r} is duplicate or reserved")
        if not callable(fn):
            raise GraphError(f"node {name!r} needs a callable")
        self._nodes[name] = fn
        return self

    def add_edge(self, src: str, dst: str) -> StateGraph:
        self._edges[src] = dst
        return self

    def add_conditional_edges(self, src: str, router: Router) -> StateGraph:
        self._routers[src] = router
        return self

    def set_entry_point(self, name: str) -> StateGraph:
        self._entry = name
        return self

    def compile(self) -> CompiledGraph:
        if not self._entry:
            raise GraphError("no entry point set")
        if self._entry not in self._nodes:
            raise GraphError(f"entry point {self._entry!r} is not a node")
        for src in self._nodes:
            if src not in self._edges and src not in self._routers:
                raise GraphError(f"node {src!r} has no outgoing edge or router")
        for src, dst in self._edges.items():
            if src not in self._nodes:
                raise GraphError(f"edge source {src!r} is not a node")
            if dst != END and dst not in self._nodes:
                raise GraphError(f"edge target {dst!r} is not a node or END")
        for src in self._routers:
            if src not in self._nodes:
                raise GraphError(f"router source {src!r} is not a node")
        return CompiledGraph(self)


class CompiledGraph:
    """Executable graph. One ``invoke``/``resume`` call drives nodes until ``END``."""

    def __init__(self, spec: StateGraph):
        self.name = spec.name
        self._nodes = dict(spec._nodes)
        self._edges = dict(spec._edges)
        self._routers = dict(spec._routers)
        if spec._entry is None:  # compile() guarantees an entry; this narrows the type honestly
            raise GraphError("compiled graph without entry point")
        self.entry: str = spec._entry

    def invoke(self, state: State, *, checkpoint_id: Optional[str] = None, max_steps: int = 1000) -> State:
        """Run from a fresh state, or continue a crashed run that shares ``checkpoint_id``.
        Without a ``checkpoint_id`` every call is a fresh run (a fresh uuid)."""
        cid = checkpoint_id or uuid.uuid4().hex
        last = _last_checkpoint(cid) if checkpoint_id else None
        if last is None:
            step, cur, carried = 0, self.entry, dict(state)
        elif last["status"] == "interrupted":
            raise GraphError(
                f"checkpoint {cid} is interrupted at node {last['node']!r}; call resume()"
            )
        else:
            step, cur, carried = last["step"] + 1, last["next_node"], json.loads(last["state_json"])
        return self._drive(cid, step, cur, carried, max_steps)

    def resume(self, checkpoint_id: str, value: Any = None, max_steps: int = 1000) -> State:
        """Continue a crashed run, or deliver ``value`` to the interrupted node and continue."""
        last = _last_checkpoint(checkpoint_id)
        if last is None:
            raise GraphError(f"unknown checkpoint {checkpoint_id!r}")
        carried = json.loads(last["state_json"])
        if last["status"] != "interrupted":
            return self._drive(checkpoint_id, last["step"] + 1, last["next_node"], carried, max_steps)
        token = _resume_value.set(value)
        try:
            carried, nxt = self._step(checkpoint_id, last["step"], last["node"], carried)
        finally:
            _resume_value.reset(token)
        return self._drive(checkpoint_id, last["step"] + 1, nxt, carried, max_steps)

    def state_at(self, checkpoint_id: str) -> Optional[State]:
        """State of the latest checkpoint row, or None when the run never started."""
        last = _last_checkpoint(checkpoint_id)
        return json.loads(last["state_json"]) if last else None

    def _drive(self, cid: str, step: int, cur: str, carried: State, budget: int = 1000) -> State:
        while cur != END:
            if budget <= 0:
                raise GraphError(f"checkpoint {cid} exceeded its step budget at node {cur!r}")
            budget -= 1
            carried, nxt = self._step(cid, step, cur, carried)
            step, cur = step + 1, nxt
        return carried

    def _step(self, cid: str, step: int, node: str, carried: State) -> tuple[State, str]:
        fn = self._nodes[node]
        try:
            result = _step_writes.run_step(
                checkpoint_id=cid, ns=self.name, step=step, node=node,
                payload_hash=_payload_hash(carried),
                run=lambda: _node_result(node, fn, carried),
            )
        except InterruptSignal as sig:
            _save(cid, step, node, node, carried, "interrupted", sig.payload)
            raise GraphInterrupt(cid, step, node, sig.payload) from None
        if result is _step_writes.SKIPPED:
            raise RecoveryUncertain(
                f"step {step} node {node!r} of checkpoint {cid} booked its write but never "
                "checkpointed; reconcile the side effect before resuming"
            )
        carried = {**carried, **result}
        nxt = self._route(node, carried)
        _save(cid, step, node, nxt, carried, "done", None)
        return carried, nxt

    def _route(self, node: str, state: State) -> str:
        router = self._routers.get(node)
        if router is None:
            return self._edges[node]  # compile() guarantees presence
        nxt = router(state)
        if nxt != END and nxt not in self._nodes:
            raise GraphError(f"router of {node!r} returned unknown node {nxt!r}")
        return nxt


def _node_result(node: str, fn: NodeFn, state: State) -> State:
    out = fn(dict(state))
    if out is None:
        return {}
    if not isinstance(out, dict):
        raise GraphError(f"node {node!r} must return a dict or None, got {type(out).__name__}")
    return out


# --- CrewAI Flow-style declarative layer ---------------------------------------------------------------

_START_ATTR = "_workflow_start"
_LISTEN_ATTR = "_workflow_listen"


def start(fn):
    """Mark the flow's single entry method."""
    setattr(fn, _START_ATTR, True)
    return fn


def listen(*names: str):
    """Mark a method to run after each named method (or ``END``)."""
    def deco(fn):
        setattr(fn, _LISTEN_ATTR, tuple(names))
        return fn
    return deco


def build_flow(target: Any, name: str = "flow") -> CompiledGraph:
    """Compile a class/instance whose marked methods form the graph. Unmarked methods are
    ordinary helpers. A node nothing listens to ends the flow (auto-edge to ``END``)."""
    obj = target() if isinstance(target, type) else target
    starts: list[str] = []
    listens: list[tuple[str, tuple[str, ...]]] = []
    for attr in vars(type(obj)).values():
        fn = getattr(attr, "__func__", attr)
        if getattr(fn, _START_ATTR, False):
            starts.append(attr.__name__)
        elif getattr(fn, _LISTEN_ATTR, None):
            listens.append((attr.__name__, getattr(fn, _LISTEN_ATTR)))
    if len(starts) != 1:
        raise GraphError(f"a flow needs exactly one @start method (found {len(starts)})")
    graph = StateGraph(name)
    for method in starts + [m for m, _ in listens]:
        graph.add_node(method, getattr(obj, method))
    graph.set_entry_point(starts[0])
    for method, sources in listens:
        for src in sources:
            graph.add_edge(src, method)
    for node in list(graph._nodes):
        if node not in graph._edges and node not in graph._routers:
            graph.add_edge(node, END)
    return graph.compile()
