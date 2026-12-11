"""Read-only approval inbox for the desktop ops card (HANEKA B4 views / D3).

The kernel's approval queue is in-process state owned by :mod:`tools.approval`
(``_gateway_queues``: session_key → pending ``_ApprovalEntry`` list). The web
server runs in the same process as the gateway it serves, so the inbox reads it
through the module's read-only snapshot helper — the same seam
``web_server_idle_proof`` already uses for the pending count. Entry payloads are
the replay-safe, redacted prompt dicts the queue hands to clients; nothing here
answers, withdraws or reorders an approval. No approve/deny HTTP endpoint
exists upstream, so the card is display-only by design.
"""

from typing import Any, Dict, List

from fastapi import APIRouter

router = APIRouter()


def _read_inbox() -> dict[str, Any]:
    try:
        from tools.approval import snapshot_gateway_approvals
    except Exception:
        return {"total": 0, "items": []}
    try:
        items: list[dict[str, Any]] = snapshot_gateway_approvals()
    except Exception:
        # Queue unreadable (import-time shim, locked state): an empty inbox.
        return {"total": 0, "items": []}
    return {"total": len(items), "items": items}


@router.get("/api/approvals/inbox")
async def approvals_inbox() -> dict[str, Any]:
    """Pending kernel approvals across all sessions: {total, items}. Read-only."""
    return _read_inbox()
