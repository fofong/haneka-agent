"""Task-level write idempotency: the pure-additive ``step_writes`` table in the shared ``state.db``.

A task step that has landed books its deterministic identity — ``task_id =
hash(checkpoint_id|ns|step|node)`` — *before* the caller checkpoints progress; on recovery, a step
whose ``task_id`` already has a row is skipped instead of re-executed, so a resumed run replays
zero completed side effects. The keyed-once shape follows ``hermes_state_detached_results`` ("record
once, keyed by the event's unit id"); the table is additive DDL only (``CREATE TABLE IF NOT EXISTS``
+ ``add_column_if_missing``), never touching an existing kernel table. Steps are ordered within a
checkpoint by ``step`` so a resume can scan forward from the last booked write. Gated by
``database.step_writes`` (default ON since ``workflow_graph`` books through it) or
``HERMES_STEP_WRITES``; with the gate explicitly off, :func:`run_step` is a transparent
pass-through and recovery re-executes everything (the honest bare-run baseline the idempotency
fixtures compare against).
"""

from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
import threading
import time
from typing import Any, Callable, List, Optional

from hermes_cli.sqlite_util import add_column_if_missing, open_db
from hermes_constants import get_process_hermes_home

logger = logging.getLogger(__name__)
_DB_LOCK = threading.Lock()


class _Skipped:
    """Sentinel returned by :func:`run_step` when the step's prior write was found (zero re-run)."""

    _instance: Optional[_Skipped] = None

    def __new__(cls) -> _Skipped:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "step_writes.SKIPPED"


SKIPPED = _Skipped()


def _flag(name: str, config_path: tuple[str, str], default: bool = True) -> bool:
    """``HERMES_*`` env wins, else the config gate (``default`` when the key is absent)."""
    raw = os.environ.get(name)
    if raw is not None:
        return raw.strip().lower() not in {"", "0", "false", "no", "off"}
    try:
        from hermes_cli.config import load_config

        section = (load_config() or {}).get(config_path[0]) or {}
        value = section.get(config_path[1], default)
    except Exception:
        return default
    return (
        value.strip().lower() not in {"", "0", "false", "no", "off"}
        if isinstance(value, str)
        else bool(value)
    )


def step_writes_enabled(config: Optional[dict[str, Any]] = None) -> bool:
    """Read the ``database.step_writes`` gate (env ``HERMES_STEP_WRITES`` overrides; default on)."""
    if config is not None:
        value = (config.get("database") or {}).get("step_writes", True)
        return (
            value.strip().lower() not in {"", "0", "false", "no", "off"}
            if isinstance(value, str)
            else bool(value)
        )
    return _flag("HERMES_STEP_WRITES", ("database", "step_writes"))


def _db_path():
    return get_process_hermes_home() / "state.db"


def _connect() -> sqlite3.Connection:
    return open_db(
        _db_path(),
        db_label="state.db (step_writes)",
        busy_timeout_ms=10_000,
        initialize=_initialize_schema,
    )


def _transaction():
    from hermes_cli.sqlite_util import transaction

    return transaction(_connect())


def _initialize_schema(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS step_writes (
            task_id TEXT PRIMARY KEY,
            checkpoint_id TEXT NOT NULL,
            ns TEXT NOT NULL,
            step INTEGER NOT NULL,
            node TEXT NOT NULL,
            payload_hash TEXT NOT NULL,
            written_at REAL NOT NULL
        )""")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_step_writes_checkpoint_step "
        "ON step_writes(checkpoint_id, step)"
    )
    # Pure-additive column for stores created before provenance was booked (kernel idiom:
    # reconciliation may add columns, it must never skip one).
    add_column_if_missing(
        conn, "step_writes", "producer_version", "producer_version TEXT"
    )


# --- identity ------------------------------------------------------------------------------------


def derive_task_id(checkpoint_id: str, ns: str, step: int, node: str) -> str:
    """Deterministic task identity: the same coordinates always re-derive the same id, so a
    recovery pass can hit its own pre-crash writes without remembering anything else."""
    blob = f"{checkpoint_id}|{ns}|{step}|{node}"
    return hashlib.sha256(blob.encode("utf-8", "replace")).hexdigest()[:24]


# --- write / hit ---------------------------------------------------------------------------------


def record_step_write(
    checkpoint_id: str,
    ns: str,
    step: int,
    node: str,
    payload_hash: str,
    producer_version: Optional[str] = None,
) -> str:
    """Book a landed step (INSERT OR IGNORE: re-booking the same id is a no-op, first write wins).

    Callers book *before* checkpointing so a crash between the two leaves the step booked — the
    recovery side then skips it rather than double-executing. The residual at-least-once window
    (world moved, booking lost) is inherent to write-after-effect and is what the effect ledger's
    UNCERTAIN reconciliation covers.
    """
    task_id = derive_task_id(checkpoint_id, ns, step, node)
    now = time.time()
    with _DB_LOCK, _transaction() as conn:
        conn.execute(
            """INSERT OR IGNORE INTO step_writes
               (task_id, checkpoint_id, ns, step, node, payload_hash, written_at, producer_version)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                task_id,
                checkpoint_id,
                ns,
                step,
                node,
                payload_hash,
                now,
                producer_version,
            ),
        )
    return task_id


def has_step_write(task_id: str) -> bool:
    """True when a step identity already has a booked write (recovery: skip, do not re-run)."""
    with _DB_LOCK, _transaction() as conn:
        return (
            conn.execute(
                "SELECT 1 FROM step_writes WHERE task_id=? LIMIT 1", (task_id,)
            ).fetchone()
            is not None
        )


def step_write_hit(checkpoint_id: str, ns: str, step: int, node: str) -> bool:
    """Hit test on raw coordinates (derives the id; the recovery-side lookup)."""
    return has_step_write(derive_task_id(checkpoint_id, ns, step, node))


def list_step_writes(checkpoint_id: str) -> list[dict[str, Any]]:
    """Every booked step of a checkpoint, ordered by ``step`` (resume scans forward from here)."""
    with _DB_LOCK, _transaction() as conn:
        rows = conn.execute(
            "SELECT * FROM step_writes WHERE checkpoint_id=? ORDER BY step",
            (checkpoint_id,),
        ).fetchall()
        return [dict(r) for r in rows]


# --- single call surface -------------------------------------------------------------------------


def run_step(
    *,
    checkpoint_id: str,
    ns: str,
    step: int,
    node: str,
    payload_hash: str,
    run: Callable[[], Any],
) -> Any:
    """The one function a task loop needs: skip-if-booked, else run-then-book.

    Disabled (default) it is a transparent pass-through — every step re-executes on recovery (the
    bare-run baseline). Enabled, a step whose write was booked before the crash returns
    :data:`SKIPPED` and ``run`` is never called; a fresh step runs first and books only on
    success, so a failed step stays unbooked and is retried by policy.
    """
    if not step_writes_enabled():
        return run()
    if step_write_hit(checkpoint_id, ns, step, node):
        return SKIPPED
    result = run()
    record_step_write(checkpoint_id, ns, step, node, payload_hash)
    return result
