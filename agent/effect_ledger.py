"""Durable tool-level effect ledger: an intent is persisted before the side effect runs, execution
is fenced by a lease token, and a terminal state is booked only by verification — CONFIRMED (an
independent probe or receipt proves the effect), UNCERTAIN (execution was interrupted or the result
could not be verified: reconcile, never blindly replay), PAUSED (uncertain and unverifiable: held
for a human/reconciliation pass). Same family as ``gateway/delivery_ledger`` (rows in the shared
``state.db``; WAL, owner pid + process-start liveness, bounded retention) and deliberately reuses
the kernel's three existing ledger stances instead of inventing a fourth: an interrupted attempt
becomes uncertain only after its owner is proved gone and is never re-fired (``cron/executions``:
"not a retry queue"), a pause is lifted only by the exact pause identity it created
(``cron/scheduler_authority``), and an ambiguous attempt is labelled, never silently re-done
(``gateway/delivery_ledger`` crash semantics). Terminal states are immutable; UNCERTAIN/PAUSED are
actionable rows an operator or reconciler resolves through :func:`reconcile`. When the ledger is
enabled its storage is a hard dependency of :func:`run_guarded` — failing to persist an intent
fails closed and the side effect does not run. Gated by ``agent.effect_ledger`` (default off) or
``HERMES_EFFECT_LEDGER``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from hermes_cli.sqlite_util import add_column_if_missing, open_db
from hermes_constants import get_process_hermes_home

logger = logging.getLogger(__name__)
_DB_LOCK = threading.Lock()

# State machine: intent -> executing -> confirmed | uncertain | paused. ``confirmed`` is final;
# ``uncertain``/``paused`` only move through reconcile(), never through a re-execution path.
_STATES = ("intent", "executing", "confirmed", "uncertain", "paused")
_STATUS_CHECK = "('" + "','".join(_STATES) + "')"
# A claim's lease must be renewed (or the effect finished) within this window; a dead owner's row
# is swept to uncertain, a live owner may outlive the lease and simply finish fenced.
DEFAULT_LEASE_SECONDS = 600.0
_RETENTION_SECONDS = 30 * 24 * 60 * 60
_MAX_ROWS = 2000


class EffectHeld(RuntimeError):
    """The effect cannot run right now: an earlier attempt is in flight, uncertain, or paused.

    Never a permission to retry — the row must be reconciled (or its owner proved gone and swept)
    first, so a blind retry cannot double the external side effect.
    """

    def __init__(self, effect_id: str, decision: str):
        super().__init__(
            f"effect {effect_id} is held ({decision}); reconcile before any retry"
        )
        self.effect_id = effect_id
        self.decision = decision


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


def ledger_enabled(config: Optional[dict[str, Any]] = None) -> bool:
    """Read the ``agent.effect_ledger`` gate (env ``HERMES_EFFECT_LEDGER`` overrides; default off)."""
    if config is not None:
        value = (config.get("agent") or {}).get("effect_ledger", False)
        return (
            value.strip().lower() not in {"", "0", "false", "no", "off"}
            if isinstance(value, str)
            else bool(value)
        )
    return _flag("HERMES_EFFECT_LEDGER", ("agent", "effect_ledger"))


def _db_path():
    return get_process_hermes_home() / "state.db"


def _connect() -> sqlite3.Connection:
    return open_db(
        _db_path(),
        db_label="state.db (effect_ledger)",
        busy_timeout_ms=10_000,
        initialize=_initialize_schema,
    )


def _transaction():
    from hermes_cli.sqlite_util import transaction

    return transaction(_connect())


def _initialize_schema(conn: sqlite3.Connection) -> None:
    conn.execute(f"""CREATE TABLE IF NOT EXISTS effect_ledger (
            effect_id TEXT PRIMARY KEY,
            task_id TEXT,
            tool_name TEXT NOT NULL,
            args_hash TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN
              {_STATUS_CHECK}),
            attempts INTEGER NOT NULL DEFAULT 0,
            fence_token INTEGER NOT NULL DEFAULT 0,
            owner_pid INTEGER,
            owner_started_at INTEGER,
            lease_expires_at REAL,
            receipt TEXT,
            result TEXT,
            pause_identity TEXT,
            last_error TEXT,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        )""")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_effect_ledger_state_updated "
        "ON effect_ledger(state, updated_at)"
    )
    # Pure-additive column for stores created before ``result`` carried replay payloads.
    add_column_if_missing(conn, "effect_ledger", "result", "result TEXT")


# --- identity ------------------------------------------------------------------------------------


def hash_args(args: Any) -> str:
    """Canonical hash of the effect's arguments: same call re-identifies, any change re-identifies."""
    blob = json.dumps(args, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8", "replace")).hexdigest()[:24]


def compute_effect_id(task_id: Optional[str], tool_name: str, args_hash: str) -> str:
    """Idempotency key: stable for the same logical step + tool + args, so a re-entry hits the row."""
    return hashlib.sha256(
        f"{task_id or ''}|{tool_name}|{args_hash}".encode("utf-8", "replace")
    ).hexdigest()[:24]


# --- owner liveness (cron/executions stance: inability to prove death must not rewrite state) ----


def _start_time(pid: int) -> Optional[int]:
    try:
        from gateway.status import (
            get_process_start_time,
        )  # lazy: tests monkeypatch gateway.status

        return get_process_start_time(pid)
    except Exception:
        return None


def _owner_alive(pid: Any, started_at: Any) -> bool:
    if not pid:
        return False
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    try:
        from gateway.status import _pid_exists

        if not _pid_exists(pid):
            return False
    except Exception:
        return True  # cannot prove death -> assume alive
    current = _start_time(pid)
    if current is None or started_at is None:
        return True
    try:
        from gateway.status import start_time_fingerprints_match

        return start_time_fingerprints_match(started_at, current)
    except (TypeError, ValueError):
        return True


def _owner_stamp() -> tuple[int, Optional[int]]:
    pid = os.getpid()
    return pid, _start_time(pid)


def _fetch(conn: sqlite3.Connection, effect_id: str) -> Optional[dict[str, Any]]:
    row = conn.execute(
        "SELECT * FROM effect_ledger WHERE effect_id=?", (effect_id,)
    ).fetchone()
    return dict(row) if row is not None else None


def _as_decision(row: dict[str, Any]) -> str:
    return {
        "confirmed": "skip_confirmed",
        "uncertain": "hold_uncertain",
        "paused": "hold_paused",
    }[row["state"]]


# --- intent / claim ------------------------------------------------------------------------------


def record_intent(
    *, effect_id: str, tool_name: str, args_hash: str, task_id: Optional[str] = None
) -> str:
    """Persist the intent to act before acting. Returns the decision the caller must obey:

    ``execute``         fresh intent booked — claim(), then perform the side effect;
    ``skip_confirmed``  an earlier attempt already CONFIRMED this effect — zero re-execution;
    ``hold_uncertain``  an attempt's outcome is unknown — reconcile, never blind-replay;
    ``hold_paused``     held for reconciliation — never auto-replay;
    ``in_flight``       a live owner holds the claim.
    """
    now = time.time()
    with _DB_LOCK, _transaction() as conn:
        row = _fetch(conn, effect_id)
        if row is not None:
            if row["state"] in ("confirmed", "uncertain", "paused"):
                return _as_decision(row)
            # intent/executing: only a PROVED-dead owner may have its attempt marked uncertain
            # (cron/executions: a failed liveness read is not proof of death).
            if not _owner_alive(row["owner_pid"], row["owner_started_at"]):
                conn.execute(
                    """UPDATE effect_ledger SET state='uncertain', owner_pid=NULL,
                       lease_expires_at=NULL, last_error=?, updated_at=?
                       WHERE effect_id=? AND state IN ('intent','executing')""",
                    ("owner died before a terminal state was booked", now, effect_id),
                )
                return "hold_uncertain"
            return "in_flight"
        conn.execute(
            """INSERT INTO effect_ledger (effect_id, task_id, tool_name, args_hash, state,
                 attempts, fence_token, created_at, updated_at)
               VALUES (?, ?, ?, ?, 'intent', 0, 0, ?, ?)
               ON CONFLICT(effect_id) DO NOTHING""",
            (effect_id, task_id, tool_name, args_hash, now, now),
        )
        if conn.execute("SELECT changes()").fetchone()[0] == 0:
            row = _fetch(conn, effect_id)  # a concurrent writer booked it first
            return (
                _as_decision(row)
                if row and row["state"] in ("confirmed", "uncertain", "paused")
                else "in_flight"
            )
        return "execute"


def claim(
    effect_id: str, *, lease_seconds: float = DEFAULT_LEASE_SECONDS
) -> Optional[int]:
    """Take the fenced claim: ``intent`` -> ``executing`` with a fresh fence token.

    Every claim bumps the fence, so a zombie from a previous claim can never commit: all terminal
    writes are CAS'd on the fence the caller holds (cron/scheduler side_effect_fence semantics).
    """
    now = time.time()
    pid, started = _owner_stamp()
    with _DB_LOCK, _transaction() as conn:
        cur = conn.execute(
            """UPDATE effect_ledger SET state='executing', attempts=attempts+1,
                 fence_token=fence_token+1, owner_pid=?, owner_started_at=?, lease_expires_at=?,
                 updated_at=?
               WHERE effect_id=? AND state='intent'""",
            (pid, started, now + lease_seconds, now, effect_id),
        )
        if cur.rowcount == 0:
            return None
        row = _fetch(conn, effect_id)
        return int(row["fence_token"]) if row else None


# --- fenced terminal writes ----------------------------------------------------------------------


def _fenced_update(
    effect_id: str,
    fence: int,
    state: str,
    *,
    receipt: Optional[str] = None,
    result: Optional[str] = None,
    error: Optional[str] = None,
    pause_identity: Optional[str] = None,
) -> bool:
    """CAS a terminal state on the caller's fence; a stale (zombie) fence is rejected, unchanged."""
    now = time.time()
    with _DB_LOCK, _transaction() as conn:
        cur = conn.execute(
            """UPDATE effect_ledger SET state=?, owner_pid=NULL, lease_expires_at=NULL,
                 receipt=COALESCE(?, receipt), result=COALESCE(?, result),
                 pause_identity=COALESCE(?, pause_identity), last_error=?, updated_at=?
               WHERE effect_id=? AND state='executing' AND fence_token=?""",
            (state, receipt, result, pause_identity, error, now, effect_id, fence),
        )
        return cur.rowcount > 0


def mark_confirmed(
    effect_id: str,
    fence: int,
    *,
    receipt: Optional[str] = None,
    result: Optional[str] = None,
) -> bool:
    """Book CONFIRMED (verification proved the effect landed). Final; immutable afterwards."""
    return _fenced_update(effect_id, fence, "confirmed", receipt=receipt, result=result)


def mark_uncertain(effect_id: str, fence: int, *, error: str = "") -> bool:
    """Book UNCERTAIN (interrupted / unverifiable outcome). Reconcile, never blind-replay."""
    return _fenced_update(effect_id, fence, "uncertain", error=error or None)


def mark_paused(effect_id: str, fence: int, *, reason: str = "") -> bool:
    """Book PAUSED (high-risk and unverifiable): held for the reconciliation pass."""
    identity = json.dumps({"paused_at": time.time(), "reason": reason}, sort_keys=True)
    return _fenced_update(
        effect_id, fence, "paused", pause_identity=identity, error=reason or None
    )


# --- reconciliation ------------------------------------------------------------------------------


def reconcile(
    effect_id: str,
    *,
    verified: bool,
    receipt: Optional[str] = None,
    pause_identity: Optional[str] = None,
) -> str:
    """The reconciliation entry for "the external world moved but our receipt was lost".

    ``uncertain`` + verified -> ``confirmed`` (the proof retires the row); ``uncertain`` + not
    verified -> ``paused`` (booked with its exact pause identity). ``paused`` lifts only for the
    exact pause identity it carries (cron/scheduler_authority: an unrelated or forged identity
    never touches it); a verified lift confirms, an unverified one leaves it held.
    """
    now = time.time()
    with _DB_LOCK, _transaction() as conn:
        row = _fetch(conn, effect_id)
        if row is None:
            return "missing"
        state = row["state"]
        if state == "confirmed":
            return "confirmed"  # terminal and immutable
        if state in ("intent", "executing"):
            return (
                state  # an attempt is still owned; reconcile only terminal-unknown rows
            )
        if state == "uncertain":
            if verified:
                conn.execute(
                    """UPDATE effect_ledger SET state='confirmed', receipt=COALESCE(?, receipt),
                       updated_at=? WHERE effect_id=? AND state='uncertain'""",
                    (receipt, now, effect_id),
                )
                return "confirmed"
            identity = json.dumps(
                {"paused_at": now, "reason": "reconcile could not verify"},
                sort_keys=True,
            )
            conn.execute(
                """UPDATE effect_ledger SET state='paused', pause_identity=?, last_error=?,
                   updated_at=? WHERE effect_id=? AND state='uncertain'""",
                (identity, "held after failed reconciliation", now, effect_id),
            )
            return "paused"
        # paused: only the exact pause this row recorded is ever lifted.
        if row["pause_identity"] and pause_identity != row["pause_identity"]:
            return "paused_identity_mismatch"
        if verified:
            conn.execute(
                """UPDATE effect_ledger SET state='confirmed', receipt=COALESCE(?, receipt),
                   updated_at=? WHERE effect_id=? AND state='paused'""",
                (receipt, now, effect_id),
            )
            return "confirmed"
        return "paused"


def sweep_dead_owners() -> int:
    """Mark executing rows whose owner is proved gone as ``uncertain`` — without scheduling retries."""
    now = time.time()
    swept = 0
    with _DB_LOCK, _transaction() as conn:
        rows = conn.execute(
            "SELECT effect_id, owner_pid, owner_started_at FROM effect_ledger WHERE state='executing'"
        ).fetchall()
        for effect_id, pid, started in rows:
            if _owner_alive(pid, started):
                continue
            conn.execute(
                """UPDATE effect_ledger SET state='uncertain', owner_pid=NULL,
                   lease_expires_at=NULL, last_error=?, updated_at=?
                   WHERE effect_id=? AND state='executing'""",
                (
                    "owner died mid-effect; outcome unknown, not replayed",
                    now,
                    effect_id,
                ),
            )
            swept += 1
        _prune_unlocked(conn, now)
    return swept


# --- queries / retention -------------------------------------------------------------------------


def get_effect(effect_id: str) -> Optional[dict[str, Any]]:
    with _DB_LOCK, _transaction() as conn:
        return _fetch(conn, effect_id)


def list_effects(state: Optional[str] = None) -> List[dict[str, Any]]:
    with _DB_LOCK, _transaction() as conn:
        if state:
            rows = conn.execute(
                "SELECT * FROM effect_ledger WHERE state=? ORDER BY updated_at",
                (state,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM effect_ledger ORDER BY updated_at"
            ).fetchall()
        return [dict(r) for r in rows]


def _prune_unlocked(conn: sqlite3.Connection, now: float) -> None:
    """Drop CONFIRMED rows past retention (uncertain/paused are actionable and never auto-pruned),
    then bound the table by evicting the oldest confirmed rows first (delivery_ledger's shape).
    """
    conn.execute(
        "DELETE FROM effect_ledger WHERE state='confirmed' AND updated_at < ?",
        (now - _RETENTION_SECONDS,),
    )
    total = conn.execute("SELECT COUNT(*) FROM effect_ledger").fetchone()[0]
    if total > _MAX_ROWS:
        conn.execute(
            """DELETE FROM effect_ledger WHERE effect_id IN (
                 SELECT effect_id FROM effect_ledger
                 ORDER BY CASE state WHEN 'confirmed' THEN 0 ELSE 1 END, updated_at ASC
                 LIMIT ?)""",
            (total - _MAX_ROWS,),
        )


# --- single call surface -------------------------------------------------------------------------


def run_guarded(
    *,
    task_id: Optional[str],
    tool_name: str,
    args: Any,
    execute: Callable[[], Any],
    verify: Optional[Callable[[Any], bool]] = None,
    lease_seconds: float = DEFAULT_LEASE_SECONDS,
) -> Any:
    """The one function a tool-dispatch seam needs: intent -> claim -> execute -> verify -> book.

    Disabled (default) it is a transparent pass-through. Enabled it is fail-closed: if the intent
    cannot be persisted the side effect does not run. A CONFIRMED replay returns the stored
    result without touching the world; uncertain/paused/in-flight raise :class:`EffectHeld` —
    the caller reconciles, it does not retry. ``verify`` is the independent probe: without it the
    executor's own success is taken as proof (weaker; callers with a queryable effect should pass
    one).
    """
    if not ledger_enabled():
        return execute()
    effect_id = compute_effect_id(task_id, tool_name, hash_args(args))
    decision = record_intent(
        effect_id=effect_id,
        tool_name=tool_name,
        args_hash=hash_args(args),
        task_id=task_id,
    )
    if decision == "skip_confirmed":
        row = get_effect(effect_id)
        stored = (row or {}).get("result")
        return json.loads(stored) if stored else None
    if decision != "execute":
        raise EffectHeld(effect_id, decision)
    fence = claim(effect_id, lease_seconds=lease_seconds)
    if fence is None:
        raise EffectHeld(effect_id, "in_flight")
    try:
        result = execute()
    except BaseException as exc:
        # The exception may arrive after the world already moved: fail-safe to uncertain.
        _safe_mark_uncertain(effect_id, fence, f"{type(exc).__name__}: {exc}")
        raise
    ok = True if verify is None else bool(verify(result))
    if not ok:
        _safe_mark_uncertain(effect_id, fence, "independent verification failed")
        raise EffectHeld(effect_id, "hold_uncertain")
    try:
        payload = json.dumps(result)
    except (TypeError, ValueError):
        payload = None
    mark_confirmed(effect_id, fence, result=payload)
    return result


def _safe_mark_uncertain(effect_id: str, fence: int, error: str) -> None:
    try:
        mark_uncertain(effect_id, fence, error=error)
    except Exception:
        logger.warning(
            "effect_ledger: could not book uncertain for %s", effect_id, exc_info=True
        )
