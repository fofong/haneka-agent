"""Read-only cron ledger blocks for the desktop cron panel (HANEKA B4 views / D3).

Two blocks the run history does not surface, both read straight from the shared
``cron/executions.db`` (writers: :mod:`cron.executions` / :mod:`cron.missed_runs`
/ :mod:`cron.delivery_outcome`):

* ``missed`` — the missed-run ledger: one terminal ``missed ×N`` row per gap,
  whose error text carries the B3b ``resume_hint`` (kind / resumable / backoff).
* ``deliveries`` — delivery receipts: every attempt whose ``delivery_outcome``
  was settled (queued → delivered / suppressed / failed).

Same read contract as the effect-ledger card: plain connection + ``PRAGMA
query_only`` (WAL-safe), a missing DB or table answers the empty structure, and
the endpoint never writes and never creates the file.
"""

import sqlite3
from typing import Any, Dict, List

from fastapi import APIRouter

from hermes_constants import get_hermes_home

router = APIRouter()

_LIMIT = 50


def _empty_ledger() -> dict[str, Any]:
    return {
        "missed": [],
        "missed_total": 0,
        "deliveries": [],
        "deliveries_total": 0,
    }


def _read_ledger() -> dict[str, Any]:
    db_path = get_hermes_home().resolve() / "cron" / "executions.db"
    # A plain connect silently *creates* a missing DB — check first, never build.
    if not db_path.exists():
        return _empty_ledger()
    try:
        conn = sqlite3.connect(str(db_path))
    except sqlite3.Error:
        return _empty_ledger()
    try:
        conn.execute("PRAGMA query_only=ON")
        conn.row_factory = sqlite3.Row
        if (
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='executions'"
            ).fetchone()
            is None
        ):
            return _empty_ledger()

        def _rows(sql: str) -> list[dict[str, Any]]:
            return [dict(row) for row in conn.execute(sql, (_LIMIT,))]

        missed = _rows(
            "SELECT id, job_id, scheduled_instant, finished_at, error FROM executions "
            "WHERE status = 'missed' ORDER BY finished_at DESC LIMIT ?"
        )
        missed_total = conn.execute(
            "SELECT COUNT(*) FROM executions WHERE status = 'missed'"
        ).fetchone()[0]
        deliveries = _rows(
            "SELECT id, job_id, status, delivery_outcome, finished_at FROM executions "
            "WHERE delivery_outcome IS NOT NULL "
            "ORDER BY COALESCE(finished_at, claimed_at) DESC LIMIT ?"
        )
        deliveries_total = conn.execute(
            "SELECT COUNT(*) FROM executions WHERE delivery_outcome IS NOT NULL"
        ).fetchone()[0]
        return {
            "missed": missed,
            "missed_total": int(missed_total),
            "deliveries": deliveries,
            "deliveries_total": int(deliveries_total),
        }
    except sqlite3.Error:
        # Missing table / locked store: nothing was ever booked here.
        return _empty_ledger()
    finally:
        conn.close()


@router.get("/api/cron/ledger")
async def cron_ledger() -> dict[str, Any]:
    """Missed-run ledger + delivery receipts for the cron panel. Read-only."""
    return _read_ledger()
