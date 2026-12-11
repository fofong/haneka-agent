"""Read-only recovery timeline for the desktop ops card (HANEKA B4 views / D3).

Direct SQLite reads against the shared ``cron/executions.db`` the cron ledger owns
(writers: :mod:`cron.executions`, :mod:`cron.incidents`, :mod:`cron.job_lease`):
the endpoint never imports those modules and never writes. The DB is WAL, so a
plain connection guarded by ``PRAGMA query_only`` is used — a ``mode=ro`` URI
connection intermittently fails on WAL databases because it still needs to map
the ``-shm`` file. A missing DB or missing tables answer the empty structure
rather than erroring: every ledger is gated off by default and the card must
render "nothing booked" instead of an error state.

The timeline stitches three durable sources into one chronological view:

* ``executions`` — recovery-relevant attempts: ``missed`` rows (each carries the
  ``resume_hint`` B3b stamps into the error text), ``unknown`` rows (an owner
  proved gone — the recovery verdict), and open handoffs (``handoff_pending``).
* ``cron_incidents`` — failure incidents with their lifecycle state.
* ``job_leases`` — the current single-holder lease per job (fence + expiry).
"""

import sqlite3
from datetime import datetime
from typing import Any, Dict, List

from fastapi import APIRouter

from hermes_constants import get_hermes_home

router = APIRouter()

_MAX_EVENTS = 50
_DETAIL_CHARS = 200


def _empty_timeline() -> dict[str, Any]:
    return {"events": [], "leases": [], "totals": {"events": 0, "leases": 0}}


def _iso(value: Any) -> Any:
    """Normalize a ledger timestamp (ISO TEXT or epoch REAL) to ISO text."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value)).isoformat(timespec="seconds")
        except (OverflowError, OSError, ValueError):
            return None
    return str(value)


def _sort_key(iso_text: Any) -> float:
    if not iso_text:
        return 0.0
    try:
        return datetime.fromisoformat(str(iso_text)).timestamp()
    except ValueError:
        return 0.0


def _clip(text: Any) -> Any:
    if text is None:
        return None
    s = str(text)
    return s if len(s) <= _DETAIL_CHARS else s[:_DETAIL_CHARS] + "…"


def _read_timeline() -> dict[str, Any]:
    db_path = get_hermes_home().resolve() / "cron" / "executions.db"
    # A plain connect silently *creates* a missing DB — check first, never build.
    if not db_path.exists():
        return _empty_timeline()
    try:
        conn = sqlite3.connect(str(db_path))
    except sqlite3.Error:
        return _empty_timeline()
    events: list[dict[str, Any]] = []
    leases: list[dict[str, Any]] = []
    try:
        conn.execute("PRAGMA query_only=ON")
        conn.row_factory = sqlite3.Row

        def _has_table(name: str) -> bool:
            return (
                conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
                ).fetchone()
                is not None
            )

        if _has_table("executions"):
            for row in conn.execute(
                "SELECT id, job_id, status, error, claimed_at, finished_at, "
                "handoff_pending, handoff_started_at, lease_fence FROM executions "
                "WHERE status IN ('missed', 'unknown') OR handoff_pending = 1 "
                "ORDER BY COALESCE(finished_at, handoff_started_at, claimed_at) DESC "
                "LIMIT ?",
                (_MAX_EVENTS,),
            ):
                kind = {
                    "missed": "missed",
                    "unknown": "recovery",
                }.get(str(row["status"]), "handoff")
                at = _iso(
                    row["finished_at"] or row["handoff_started_at"] or row["claimed_at"]
                )
                events.append(
                    {
                        "kind": kind,
                        "job_id": row["job_id"],
                        "at": at,
                        "status": row["status"],
                        "detail": _clip(row["error"]),
                        "lease_fence": row["lease_fence"],
                    }
                )

        if _has_table("cron_incidents"):
            for row in conn.execute(
                "SELECT id, job_id, state, failure_type, error, last_seen_at "
                "FROM cron_incidents ORDER BY last_seen_at DESC LIMIT ?",
                (_MAX_EVENTS,),
            ):
                events.append(
                    {
                        "kind": "incident",
                        "job_id": row["job_id"],
                        "at": _iso(row["last_seen_at"]),
                        "status": row["state"],
                        "detail": _clip(f"{row['failure_type']}: {row['error']}"),
                        "lease_fence": None,
                    }
                )

        if _has_table("job_leases"):
            now = datetime.now().timestamp()
            for row in conn.execute(
                "SELECT job_id, owner, fence, acquired_at, expires_at "
                "FROM job_leases ORDER BY expires_at DESC"
            ):
                leases.append(
                    {
                        "job_id": row["job_id"],
                        "owner": row["owner"],
                        "fence": row["fence"],
                        "acquired_at": _iso(row["acquired_at"]),
                        "expires_at": _iso(row["expires_at"]),
                        "live": bool(
                            row["expires_at"] is not None
                            and float(row["expires_at"]) > now
                        ),
                    }
                )
    except sqlite3.Error:
        # Missing table / locked store: nothing was ever booked here.
        return _empty_timeline()
    finally:
        conn.close()

    events.sort(key=lambda e: _sort_key(e["at"]), reverse=True)
    events = events[:_MAX_EVENTS]
    return {
        "events": events,
        "leases": leases,
        "totals": {"events": len(events), "leases": len(leases)},
    }


@router.get("/api/recovery/timeline")
async def recovery_timeline() -> dict[str, Any]:
    """Recovery/retry/lease timeline for the read-only desktop card."""
    return _read_timeline()
