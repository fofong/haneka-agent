"""Read-only effect-ledger stats for the desktop ops card.

Direct SQLite reads against the shared ``state.db`` the effect ledger owns
(see :mod:`agent.effect_ledger` for the writer side): the endpoint never
imports the ledger module and never writes. The DB is WAL, so a plain
connection guarded by ``PRAGMA query_only`` is used — a ``mode=ro`` URI
connection intermittently fails on WAL databases because it still needs to
map the ``-shm`` file. A missing DB or a missing table answers the empty
structure rather than erroring: the ledger is gated off by default and the
card must render "nothing booked" instead of an error state.
"""

import sqlite3
from typing import Any, Dict, List

from fastapi import APIRouter

from hermes_constants import get_process_hermes_home

router = APIRouter()

_COLUMNS = "effect_id, task_id, tool_name, state, attempts, updated_at"


def _empty_stats() -> Dict[str, Any]:
    return {"total": 0, "by_status": {}, "recent_20": []}


def _read_stats() -> Dict[str, Any]:
    db_path = get_process_hermes_home() / "state.db"
    # A plain connect silently *creates* a missing DB — check first, never build.
    if not db_path.exists():
        return _empty_stats()
    try:
        conn = sqlite3.connect(str(db_path))
    except sqlite3.Error:
        return _empty_stats()
    try:
        conn.execute("PRAGMA query_only=ON")
        conn.row_factory = sqlite3.Row
        total = conn.execute("SELECT COUNT(*) FROM effect_ledger").fetchone()[0]
        by_status = {
            row["state"]: row["n"]
            for row in conn.execute(
                "SELECT state, COUNT(*) AS n FROM effect_ledger GROUP BY state"
            )
        }
        recent: List[Dict[str, Any]] = [
            dict(row)
            for row in conn.execute(
                f"SELECT {_COLUMNS} FROM effect_ledger "
                "ORDER BY updated_at DESC LIMIT 20"
            )
        ]
        return {"total": int(total), "by_status": by_status, "recent_20": recent}
    except sqlite3.Error:
        # Missing table / locked store: the ledger never booked anything here.
        return _empty_stats()
    finally:
        conn.close()


@router.get("/api/effect-ledger/stats")
async def effect_ledger_stats() -> Dict[str, Any]:
    """Ledger totals for the read-only desktop card: {total, by_status, recent_20}."""
    return _read_stats()
