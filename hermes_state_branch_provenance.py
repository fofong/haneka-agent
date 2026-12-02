"""Fork-branch provenance and dependency contamination (A3): the pure-additive
``branch_provenance`` table in the shared ``state.db``.

The kernel's branch receipt / rewind / lineage machinery is strong at *transcript*
provenance (which session a branch came from, which build produced it — A6), but a
receipt carries no task-level digest of what a branch consumed or produced, and no
notion of "this task's output is invalid, so everything that consumed it is invalid
too". This module adds exactly that, in the ``hermes_state_step_writes`` idiom
(additive DDL only — ``CREATE TABLE IF NOT EXISTS`` + ``add_column_if_missing``,
never touching a kernel table):

- the five provenance fields — ``input_hash`` / ``output_hash`` / ``dependency_ids``
  / ``effect_refs`` (plus contamination status) — recorded per task, and stamped
  additively onto the branch receipt at fork time (the A6 ``stamp_provenance``
  pattern: a receipt without the fields predates A3 and reads back as legacy);
- contamination propagation: when a task is judged invalid, every task that
  (transitively) lists it in ``dependency_ids`` is marked ``contaminated`` —
  a BFS over the reverse dependency edges with a visited set, so cycles and
  self-loops terminate; re-marking is idempotent and never launders or re-stamps
  an already-contaminated task;
- the correction surface: :func:`correction_plan` returns the seed plus its full
  downstream closure (with each task's ``effect_refs`` so the caller can reconcile
  the effect ledger) for whatever rewind/correct loop consumes it, and
  :func:`mark_corrected` clears contamination once a task has been re-run.

Note on the rewind hook: the kernel's existing rewind
(``hermes_state_rewind.rewind_user_turn``) is a *transcript-turn* operation — it
deactivates message rows and has no task-level dependency notion to hang on. There
is therefore no in-rewind hook; the correction entry is this standalone API, and a
branch-correction loop is expected to call :func:`correction_plan` before rewinding
and :func:`mark_corrected` after re-running each task.

Gated by ``database.branch_provenance`` (default off) or ``HERMES_BRANCH_PROVENANCE``:
with the gate off the fork hook is a no-op and no rows are written — every existing
path is byte-identical (the honest bare-run baseline the counter-example fixtures
compare against).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from typing import Any, Iterable, List, Optional

from hermes_cli.sqlite_util import add_column_if_missing, open_db
from hermes_constants import get_process_hermes_home

logger = logging.getLogger(__name__)
_DB_LOCK = threading.Lock()

STATUS_CLEAN = "clean"
STATUS_CONTAMINATED = "contaminated"


def _flag(name: str, config_path: tuple[str, str]) -> bool:
    """``HERMES_*`` env wins, else the config gate (default off for every new ledger)."""
    raw = os.environ.get(name)
    if raw is not None:
        return raw.strip().lower() not in {"", "0", "false", "no", "off"}
    try:
        from hermes_cli.config import load_config

        section = (load_config() or {}).get(config_path[0]) or {}
        value = section.get(config_path[1], False)
    except Exception:
        return False
    return (
        value.strip().lower() not in {"", "0", "false", "no", "off"}
        if isinstance(value, str)
        else bool(value)
    )


def branch_provenance_enabled(config: Optional[dict[str, Any]] = None) -> bool:
    """Read the ``database.branch_provenance`` gate (env ``HERMES_BRANCH_PROVENANCE``
    overrides; default off — with it off the fork hook records nothing)."""
    if config is not None:
        value = (config.get("database") or {}).get("branch_provenance", False)
        return (
            value.strip().lower() not in {"", "0", "false", "no", "off"}
            if isinstance(value, str)
            else bool(value)
        )
    return _flag("HERMES_BRANCH_PROVENANCE", ("database", "branch_provenance"))


def _db_path():
    return get_process_hermes_home() / "state.db"


def _connect() -> sqlite3.Connection:
    return open_db(
        _db_path(),
        db_label="state.db (branch_provenance)",
        busy_timeout_ms=10_000,
        initialize=_initialize_schema,
    )


def _transaction():
    from hermes_cli.sqlite_util import transaction

    return transaction(_connect())


def _initialize_schema(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS branch_provenance (
            task_id TEXT PRIMARY KEY,
            input_hash TEXT,
            output_hash TEXT,
            dependency_ids TEXT NOT NULL DEFAULT '[]',
            effect_refs TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'clean',
            contamination_root TEXT,
            contamination_reason TEXT,
            contaminated_at REAL,
            recorded_at REAL NOT NULL,
            updated_at REAL NOT NULL
        )""")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_branch_provenance_status "
        "ON branch_provenance(status)"
    )
    # Kernel idiom: reconciliation may add columns to stores created before a field
    # existed, it must never skip one.
    add_column_if_missing(
        conn, "branch_provenance", "producer_version", "producer_version TEXT"
    )


def _ensure_schema(conn: sqlite3.Connection) -> None:
    """Same DDL on a caller's transaction (``CREATE TABLE IF NOT EXISTS`` is idempotent),
    so the fork hook can book provenance inside the branch commit."""
    _initialize_schema(conn)


def _json_list(value: Optional[Iterable[str]]) -> str:
    return json.dumps(sorted(set(value or [])), ensure_ascii=False)


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    for key in ("dependency_ids", "effect_refs"):
        try:
            d[key] = json.loads(d.get(key) or "[]")
        except (TypeError, ValueError):
            d[key] = []
    return d


# --- record ----------------------------------------------------------------------------------------


def record_provenance(
    task_id: str,
    *,
    input_hash: Optional[str] = None,
    output_hash: Optional[str] = None,
    dependency_ids: Optional[Iterable[str]] = None,
    effect_refs: Optional[Iterable[str]] = None,
    producer_version: Optional[str] = None,
) -> str:
    """Book (or amend) a task's provenance row — idempotent and contamination-preserving.

    Re-recording the same values is a no-op on the status columns: a contaminated task
    can never be laundered by re-booking its provenance (only :func:`mark_corrected`
    clears contamination). ``None`` fields mean "leave as stored"; a list replaces the
    stored list (dedup + sort keeps replays byte-identical).
    """
    now = time.time()
    with _DB_LOCK, _transaction() as conn:
        existing = conn.execute(
            "SELECT * FROM branch_provenance WHERE task_id=?", (task_id,)
        ).fetchone()
        if existing is None:
            conn.execute(
                """INSERT INTO branch_provenance
                   (task_id, input_hash, output_hash, dependency_ids, effect_refs,
                    producer_version, recorded_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    task_id,
                    input_hash,
                    output_hash,
                    _json_list(dependency_ids),
                    _json_list(effect_refs),
                    producer_version,
                    now,
                    now,
                ),
            )
        else:
            conn.execute(
                """UPDATE branch_provenance SET
                       input_hash=COALESCE(?, input_hash),
                       output_hash=COALESCE(?, output_hash),
                       dependency_ids=COALESCE(?, dependency_ids),
                       effect_refs=COALESCE(?, effect_refs),
                       producer_version=COALESCE(?, producer_version),
                       updated_at=?
                   WHERE task_id=?""",
                (
                    input_hash,
                    output_hash,
                    _json_list(dependency_ids) if dependency_ids is not None else None,
                    _json_list(effect_refs) if effect_refs is not None else None,
                    producer_version,
                    now,
                    task_id,
                ),
            )
    return task_id


def get_provenance(task_id: str) -> Optional[dict[str, Any]]:
    """The stored provenance row (JSON lists parsed), or ``None`` when unbooked."""
    with _DB_LOCK, _transaction() as conn:
        row = conn.execute(
            "SELECT * FROM branch_provenance WHERE task_id=?", (task_id,)
        ).fetchone()
        return _row_to_dict(row) if row is not None else None


def list_provenance(status: Optional[str] = None) -> list[dict[str, Any]]:
    """Every booked provenance row (optionally filtered by status), ordered by task id."""
    with _DB_LOCK, _transaction() as conn:
        if status is None:
            rows = conn.execute(
                "SELECT * FROM branch_provenance ORDER BY task_id"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM branch_provenance WHERE status=? ORDER BY task_id",
                (status,),
            ).fetchall()
        return [_row_to_dict(r) for r in rows]


# --- dependency graph ------------------------------------------------------------------------------


def _reverse_adjacency(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """``dep -> [tasks that list dep in dependency_ids]`` over every booked row."""
    adj: dict[str, list[str]] = {}
    for row in conn.execute("SELECT task_id, dependency_ids FROM branch_provenance"):
        for dep in _row_to_dict(row)["dependency_ids"]:
            adj.setdefault(dep, []).append(row["task_id"])
    return adj


def _closure_conn(conn: sqlite3.Connection, seed: str) -> list[str]:
    """BFS over reverse dependency edges from *seed*: every task that (transitively)
    depends on it. The visited set makes cycles and self-loops terminate; the seed
    itself is excluded from the result."""
    adj = _reverse_adjacency(conn)
    seen = {seed}
    order: list[str] = []
    frontier = [seed]
    while frontier:
        nxt: list[str] = []
        for node in frontier:
            for dependent in adj.get(node, []):
                if dependent not in seen:
                    seen.add(dependent)
                    order.append(dependent)
                    nxt.append(dependent)
        frontier = nxt
    return order


def downstream_closure(task_id: str) -> list[str]:
    """Every task that transitively depends on ``task_id`` (BFS order, cycle-safe)."""
    with _DB_LOCK, _transaction() as conn:
        return _closure_conn(conn, task_id)


def dependents_of(task_id: str) -> list[str]:
    """Direct downstream only (tasks that list ``task_id`` in ``dependency_ids``)."""
    with _DB_LOCK, _transaction() as conn:
        return sorted(
            row["task_id"]
            for row in conn.execute(
                "SELECT task_id, dependency_ids FROM branch_provenance"
            )
            if task_id in _row_to_dict(row)["dependency_ids"]
        )


# --- contamination ---------------------------------------------------------------------------------


def mark_contaminated(task_id: str, reason: Optional[str] = None) -> dict[str, Any]:
    """Judge a task's output invalid and propagate along ``dependency_ids``.

    The seed and every transitively-dependent task flip to ``contaminated`` in one
    transaction, each stamped with ``contamination_root=task_id`` and ``reason``.
    Cycle-safe (visited set), idempotent (an already-contaminated task keeps its
    original root/reason and is reported under ``already_contaminated``), and the
    seed is auto-booked when it has no provenance row yet.
    """
    now = time.time()
    with _DB_LOCK, _transaction() as conn:
        closure = _closure_conn(conn, task_id)
        conn.execute(
            """INSERT OR IGNORE INTO branch_provenance
               (task_id, status, recorded_at, updated_at) VALUES (?, ?, ?, ?)""",
            (task_id, STATUS_CLEAN, now, now),
        )
        newly: list[str] = []
        already: list[str] = []
        for node in [task_id] + closure:
            cur = conn.execute(
                """UPDATE branch_provenance
                   SET status=?, contamination_root=?, contamination_reason=?,
                       contaminated_at=?, updated_at=?
                   WHERE task_id=? AND status!=?""",
                (
                    STATUS_CONTAMINATED,
                    task_id,
                    reason,
                    now,
                    now,
                    node,
                    STATUS_CONTAMINATED,
                ),
            )
            (newly if cur.rowcount else already).append(node)
        return {
            "seed": task_id,
            "newly_contaminated": newly,
            "already_contaminated": already,
        }


def is_contaminated(task_id: str) -> bool:
    with _DB_LOCK, _transaction() as conn:
        row = conn.execute(
            "SELECT status FROM branch_provenance WHERE task_id=?", (task_id,)
        ).fetchone()
        return row is not None and row["status"] == STATUS_CONTAMINATED


def list_contaminated() -> list[dict[str, Any]]:
    """Every contaminated task with its root and reason (the query surface)."""
    return list_provenance(status=STATUS_CONTAMINATED)


def correction_plan(task_id: str) -> dict[str, Any]:
    """The correction surface for a judged-invalid task: the seed plus its full
    downstream closure — exactly the tasks a rewind/correct loop must re-do, each
    carrying its ``effect_refs`` so external side effects can be reconciled against
    the effect ledger before replay.

    This is the standalone correction entry (the kernel's ``rewind_user_turn`` is a
    transcript-turn operation with no task-level hook to attach to): consume the
    plan, re-run each task, then :func:`mark_corrected` it.
    """
    with _DB_LOCK, _transaction() as conn:
        closure = _closure_conn(conn, task_id)
        tasks: list[dict[str, Any]] = []
        for node in [task_id] + closure:
            row = conn.execute(
                "SELECT * FROM branch_provenance WHERE task_id=?", (node,)
            ).fetchone()
            if row is not None:
                d = _row_to_dict(row)
                tasks.append(
                    {
                        "task_id": d["task_id"],
                        "status": d["status"],
                        "input_hash": d["input_hash"],
                        "output_hash": d["output_hash"],
                        "effect_refs": d["effect_refs"],
                        "contamination_root": d["contamination_root"],
                    }
                )
        return {"seed": task_id, "tasks": tasks}


def mark_corrected(task_id: str, *, output_hash: Optional[str] = None) -> list[str]:
    """Book a completed correction: clear contamination on the task (and update its
    ``output_hash`` when the re-run produced a new digest). Returns the cleared ids.

    Downstream tasks are NOT auto-cleared — a corrected upstream only makes a
    downstream re-runnable; each re-run task books its own correction, so a partial
    correction never pretends the whole subtree is clean again.
    """
    now = time.time()
    with _DB_LOCK, _transaction() as conn:
        cur = conn.execute(
            """UPDATE branch_provenance
               SET status=?, contamination_root=NULL, contamination_reason=NULL,
                   contaminated_at=NULL,
                   output_hash=COALESCE(?, output_hash),
                   updated_at=?
               WHERE task_id=? AND status=?""",
            (STATUS_CLEAN, output_hash, now, task_id, STATUS_CONTAMINATED),
        )
        return [task_id] if cur.rowcount else []


# --- fork hook (branch receipt stamping) -----------------------------------------------------------


def fork_input_hash(parent_id: str, child_id: str, copied_row_ids: list[int]) -> str:
    """Deterministic digest of what the fork consumed: parent lineage tip, child id,
    and the copied transcript rows — the same fork re-derives the same input hash."""
    blob = f"{parent_id}|{child_id}|{','.join(str(i) for i in copied_row_ids)}"
    return "sha256:" + hashlib.sha256(blob.encode("utf-8", "replace")).hexdigest()


def stamp_fork_provenance(
    conn: sqlite3.Connection,
    receipt: dict[str, Any],
    *,
    parent_id: str,
    ancestors: Optional[Iterable[str]] = None,
    copied_row_ids: Optional[list[int]] = None,
) -> dict[str, Any]:
    """Pure-additive A3 stamp on a branch receipt inside the fork transaction (the A6
    ``stamp_provenance`` pattern): the receipt gains ``input_hash`` / ``output_hash``
    / ``dependency_ids`` / ``effect_refs`` and the ``branch_provenance`` table gains
    the child's row, on the caller's connection.

    ``dependency_ids`` is the parent's lineage (ancestors, dedup, parent last) — so
    contamination of ANY ancestor reaches the branch, not just the direct parent.
    ``output_hash``/``effect_refs`` start empty: the child books them when it lands
    its own output via :func:`record_provenance`. Flag-gated
    (``database.branch_provenance`` / ``HERMES_BRANCH_PROVENANCE``, default off):
    with the gate off this is a no-op and the receipt is byte-identical to pre-A3.
    """
    if not branch_provenance_enabled():
        return receipt
    child_id = receipt.get("session_id") or ""
    deps = [a for a in (ancestors or []) if a and a != child_id]
    if parent_id not in deps:
        deps.append(parent_id)
    input_hash = fork_input_hash(parent_id, child_id, copied_row_ids or [])
    # add_column_if_missing idiom applied to the JSON receipt: setdefault keeps any
    # value a caller already stamped; nothing is removed.
    receipt.setdefault("input_hash", input_hash)
    receipt.setdefault("output_hash", "")
    receipt.setdefault("dependency_ids", deps)
    receipt.setdefault("effect_refs", [])
    _ensure_schema(conn)
    now = time.time()
    conn.execute(
        """INSERT OR IGNORE INTO branch_provenance
           (task_id, input_hash, output_hash, dependency_ids, effect_refs,
            recorded_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (child_id, input_hash, "", _json_list(deps), "[]", now, now),
    )
    return receipt
