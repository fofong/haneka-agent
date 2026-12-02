"""Job lease on the cron executions store: a pure-additive ``job_leases`` table (same
``executions.db`` file, additive DDL only) giving each job a single live holder with a monotonically
bumping fencing token. A new claimant may take over only an expired lease, and the takeover bumps the
fence — so a zombie that slept through its lease can never commit: every fenced commit is a CAS on
``(owner, fence)`` (the cron/scheduler ``side_effect_fence`` stance, expressed as a durable table
instead of an in-process lock). This is the D2a "job lease" increment: the missed-run ledger already
exists as ``missed`` rows in ``cron/executions``, so the lease is the remaining pure-additive piece,
plus a ``lease_fence`` column on ``executions`` (``add_column_if_missing``, never skip a column) to
stamp which fence an attempt ran under. Gated by ``cron.job_lease`` (default off) or
``HERMES_JOB_LEASE``; with the gate off, :func:`lease_gate` admits every caller (the bare-run
baseline the fencing fixtures compare against) and :func:`commit_fenced` never refuses.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional

from hermes_cli.sqlite_util import add_column_if_missing, open_db

logger = logging.getLogger(__name__)
_LOCK = threading.Lock()
DEFAULT_LEASE_TTL_SECONDS = 120.0

# Optional test override, shared with cron/executions so both open the one file.
EXECUTIONS_FILE: Optional[Path] = None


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


def job_lease_enabled(config: Optional[dict] = None) -> bool:
    """Read the ``cron.job_lease`` gate (env ``HERMES_JOB_LEASE`` overrides; default off)."""
    if config is not None:
        value = (config.get("cron") or {}).get("job_lease", False)
        return (
            value.strip().lower() not in {"", "0", "false", "no", "off"}
            if isinstance(value, str)
            else bool(value)
        )
    return _flag("HERMES_JOB_LEASE", ("cron", "job_lease"))


def _connect() -> sqlite3.Connection:
    from cron.jobs import _ensure_cron_dir
    from hermes_constants import get_hermes_home

    path = EXECUTIONS_FILE or (get_hermes_home().resolve() / "cron" / "executions.db")
    _ensure_cron_dir(path.parent)
    return open_db(
        path,
        db_label="cron/executions.db (job_lease)",
        synchronous_full=True,
        initialize=_initialize_schema,
    )


def _transaction():
    from hermes_cli.sqlite_util import transaction

    return transaction(_connect())


def _initialize_schema(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS job_leases (
            job_id TEXT PRIMARY KEY,
            owner TEXT NOT NULL,
            fence INTEGER NOT NULL,
            acquired_at REAL NOT NULL,
            renews_at REAL NOT NULL,
            expires_at REAL NOT NULL
        )""")
    # Pure-additive stamp column on the executions ledger; only when the ledger already exists
    # (cron/executions._initialize_schema adds it there too — add_column_if_missing is idempotent).
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='executions'"
    ).fetchone()
    if exists is not None:
        add_column_if_missing(conn, "executions", "lease_fence", "lease_fence INTEGER")


# --- lease operations ----------------------------------------------------------------------------


def acquire(
    job_id: str, owner: str, ttl_seconds: float = DEFAULT_LEASE_TTL_SECONDS
) -> Optional[int]:
    """Take (or keep) the job's lease; ``None`` when a live lease belongs to another owner.

    A takeover of an expired lease bumps the fence, which is what makes old holders provably stale.
    """
    now = time.time()
    with _LOCK, _transaction() as conn:
        row = conn.execute(
            "SELECT owner, fence, expires_at FROM job_leases WHERE job_id=?", (job_id,)
        ).fetchone()
        if row is not None:
            held_owner, fence, expires_at = row
            if held_owner == owner:
                conn.execute(
                    "UPDATE job_leases SET renews_at=?, expires_at=? WHERE job_id=?",
                    (now, now + ttl_seconds, job_id),
                )
                return int(fence)
            if expires_at > now:
                return None  # live lease: the claimant waits or stands down
            fence = (
                int(fence) + 1
            )  # takeover: the bump invalidates every older holder's commits
            conn.execute(
                """UPDATE job_leases SET owner=?, fence=?, acquired_at=?, renews_at=?, expires_at=?
                   WHERE job_id=?""",
                (owner, fence, now, now, now + ttl_seconds, job_id),
            )
            return fence
        conn.execute(
            """INSERT INTO job_leases (job_id, owner, fence, acquired_at, renews_at, expires_at)
               VALUES (?, ?, 1, ?, ?, ?)""",
            (job_id, owner, now, now, now + ttl_seconds),
        )
        return 1


def renew(
    job_id: str, owner: str, fence: int, ttl_seconds: float = DEFAULT_LEASE_TTL_SECONDS
) -> bool:
    """Extend the lease, CAS'd on (owner, fence): a bumped-over holder cannot renew back to life."""
    now = time.time()
    with _LOCK, _transaction() as conn:
        cur = conn.execute(
            """UPDATE job_leases SET renews_at=?, expires_at=?
               WHERE job_id=? AND owner=? AND fence=?""",
            (now, now + ttl_seconds, job_id, owner, fence),
        )
        return cur.rowcount > 0


def release(job_id: str, owner: str, fence: int) -> bool:
    """Give the lease up (CAS'd on (owner, fence)): a stale holder cannot evict its successor.

    The row is expired in place rather than deleted so the fence stays monotonic per job — a fresh
    claimant after a release still bumps past every fence ever issued for that job.
    """
    now = time.time()
    with _LOCK, _transaction() as conn:
        cur = conn.execute(
            "UPDATE job_leases SET expires_at=?, renews_at=? WHERE job_id=? AND owner=? AND fence=?",
            (now, now, job_id, owner, fence),
        )
        return cur.rowcount > 0


def commit_fenced(job_id: str, owner: str, fence: Optional[int]) -> bool:
    """Gate a post-lease commit: True only while the caller still holds the live fence.

    Disabled gate: always True (bare-run baseline). Enabled: a zombie whose lease expired and was
    taken over (fence bumped) is refused — the write it wants to commit belongs to a run the fleet
    has already replaced.
    """
    if not job_lease_enabled():
        return True
    now = time.time()
    with _LOCK, _transaction() as conn:
        row = conn.execute(
            "SELECT owner, fence, expires_at FROM job_leases WHERE job_id=?", (job_id,)
        ).fetchone()
        return (
            row is not None
            and row[0] == owner
            and int(row[1]) == fence
            and row[2] > now
        )


def lease_gate(
    job_id: str, owner: str, ttl_seconds: float = DEFAULT_LEASE_TTL_SECONDS
) -> tuple[bool, Optional[int]]:
    """The single call surface for a firing path: ``(allowed, fence)``.

    Disabled (default) every caller is admitted with ``fence=None`` — no lease is taken and nothing
    is refused (the double-run baseline the fixtures prove against). Enabled, a live foreign lease
    denies entry and an admitted caller carries the fence into :func:`commit_fenced`.
    """
    if not job_lease_enabled():
        return True, None
    fence = acquire(job_id, owner, ttl_seconds)
    return (fence is not None), fence


def stamp_execution_fence(execution_id: str, fence: Optional[int]) -> None:
    """Record which lease fence an execution attempt ran under (pure-additive column; a no-op
    while the gate is off or the column has no value to carry)."""
    if fence is None or not job_lease_enabled():
        return
    with _LOCK, _transaction() as conn:
        conn.execute(
            "UPDATE executions SET lease_fence=? WHERE id=?", (fence, execution_id)
        )
