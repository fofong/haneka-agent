"""Resume-point compatibility validation (A6): drifted provenance refuses to continue.

The kernel's drift handling is repair-oriented — ``hermes_state_reconcile`` detects schema
drift and attaches declarative DDL until the store opens again, and
``hermes_state_legacy_refusal`` migrates old data shapes forward. Both directions are
"repair until resumable". This module adds the opposite verdict at the resume/fork entry:
a receipt that recorded *which build produced this history* is compared against what this
process is right now, and any element both sides can name that disagrees is drift — the
continuation is refused for a human to decide, never silently auto-repaired.

The compared elements: ``plan_hash`` (the plan digest of the semantics layer),
``producer_version`` (the code version that wrote the receipt) and
``tool_contract_version`` (the tool-schema contract the transcript's tool calls assume).
An element is only asserted when BOTH sides know it:

- a receipt predating the field (no ``producer_version``) is a legacy receipt: it passes;
  once stamping exists, new receipts are checked and old stores keep resuming;
- a current version that cannot be resolved (``unknown``) asserts nothing;
- ``plan_hash`` is only compared when the caller passes the plan hash it is resuming
  against (the plain CLI /resume has no plan, the recovery loop does).

Refusals are appended to ``resume_compat_refusals.jsonl`` under the Haneka home so every
"drift → refuse → escalate" decision leaves an evidence-chain record.

Everything here is flag-gated by ``sessions.resume_compat_check`` (default ``false``): with
the flag off the entry gates are no-ops and only the pure-additive receipt stamping runs.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from datetime import UTC, datetime
from typing import Any, Optional

logger = logging.getLogger(__name__)

# Bump when a tool-schema change makes transcripts produced by the previous contract
# unsafe to continue (renamed/retyped parameters, removed tools a history still calls).
TOOL_CONTRACT_VERSION = '1'

#: The structured refusal reason (``RuntimeStoreError.reason`` on the fork path, and the
#: ``event`` field of every evidence record).
REFUSAL_REASON = 'resume_compat_drift'

_EVIDENCE_FILENAME = 'resume_compat_refusals.jsonl'
_legacy_logged = threading.Event()


def producer_version() -> str:
    """The code version stamped into new receipts (``unknown`` when unresolvable — an
    unknown producer asserts nothing and never refuses)."""
    try:
        from hermes_cli.version_info import get_version_info

        info = get_version_info()
        version = (getattr(info, 'derived_version', '') or '').strip()
        return version or 'unknown'
    except Exception:
        logger.debug('resume-compat producer version unresolved', exc_info=True)
        return 'unknown'


def compute_plan_hash(plan: Any) -> str:
    """Canonical digest of a plan (the semantics layer's plan-hash element)."""
    payload = plan if isinstance(plan, str) else json.dumps(
        plan, sort_keys=True, separators=(',', ':'), ensure_ascii=False, default=str)
    return 'sha256:' + hashlib.sha256(payload.encode('utf-8')).hexdigest()


def stamp_provenance(receipt: dict) -> dict:
    """Stamp additive producer provenance onto a receipt before it is stored.

    Pure addition (the ``add_column_if_missing`` idiom applied to the JSON receipt):
    existing values are kept, nothing is removed, and a receipt read back from an older
    store simply lacks the fields — which ``check_receipt_compat`` treats as legacy.
    """
    receipt.setdefault('producer_version', producer_version())
    receipt.setdefault('tool_contract_version', TOOL_CONTRACT_VERSION)
    return receipt


def check_receipt_compat(
    receipt: Any,
    *,
    plan_hash: Optional[str] = None,
    producer: Optional[str] = None,
    tool_contract: Optional[str] = None,
) -> list[str]:
    """Drift reasons for one receipt against the current build; empty list = may continue.

    ``producer``/``tool_contract`` override the live values (tests, callers that resolved
    them already); ``plan_hash`` is the caller's plan digest — without it the plan element
    is unasserted on the current side and skipped.
    """
    if not isinstance(receipt, dict):
        return []
    current = {
        'producer_version': producer_version() if producer is None else producer,
        'tool_contract_version': TOOL_CONTRACT_VERSION if tool_contract is None else tool_contract,
        'plan_hash': plan_hash,
    }
    reasons: list[str] = []
    for field, now in current.items():
        saved = receipt.get(field)
        if saved is None or now is None or now == 'unknown' or saved == 'unknown':
            continue  # one side cannot name this element — nothing is asserted about it
        if str(saved) != str(now):
            reasons.append(f'{field}: receipt={saved} current={now}')
    return reasons


def compat_check_enabled() -> bool:
    """``sessions.resume_compat_check`` (default off: the gate ships dark)."""
    try:
        from hermes_cli.config import load_config_readonly

        sessions = load_config_readonly().get('sessions')
        return bool(sessions.get('resume_compat_check', False)) if isinstance(sessions, dict) else False
    except Exception:
        return False


def record_refusal(session_id: str, reasons: list[str], *, extra: Optional[dict] = None) -> None:
    """Append one refusal event to the evidence file. Never raises: losing the evidence
    line must never turn a refusal into a crash."""
    try:
        from hermes_constants import get_default_hermes_root

        path = get_default_hermes_root() / _EVIDENCE_FILENAME
        record = {
            'ts': datetime.now(UTC).isoformat(),
            'event': REFUSAL_REASON,
            'session_id': session_id,
            'reasons': reasons,
        }
        if extra:
            record.update(extra)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a', encoding='utf-8') as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + '\n')
    except Exception:
        logger.debug('resume-compat refusal evidence failed', exc_info=True)


def resume_compat_refusal(
    db: Any, session_id: str, *, plan_hash: Optional[str] = None, enabled: Optional[bool] = None,
) -> Optional[str]:
    """Resume-entry pre-gate: a human-readable refusal when ``session_id``'s receipt
    drifted from this build, ``None`` when the resume may proceed.

    Mirrors ``kanban_resume_refusal``'s posture: fails open for everything it cannot
    classify (no receipt — a plain CLI session; unreadable receipt; a lightweight adaptor
    db without ``get_meta``) and refuses only on a POSITIVE drift match. With the flag off
    (``enabled=None`` → config, default off) it never reads anything and always passes.
    """
    if not session_id:
        return None
    if not (compat_check_enabled() if enabled is None else enabled):
        return None
    try:
        from hermes_state_local import POLICY_PREFIX

        get_meta = getattr(db, 'get_meta', None)
        if get_meta is None:
            return None
        raw = get_meta(POLICY_PREFIX + session_id)
    except Exception:
        logger.warning('resume-compat receipt probe failed for %s (proceeding unclassified)',
                       session_id, exc_info=True)
        return None
    if not raw:
        return None
    try:
        receipt = json.loads(raw)
    except ValueError:
        return None
    if 'producer_version' not in receipt and not _legacy_logged.is_set():
        _legacy_logged.set()
        logger.info('resume-compat: receipt for %s predates provenance stamping; legacy receipts '
                    'pass until re-stamped by a new build', session_id)
    reasons = check_receipt_compat(receipt, plan_hash=plan_hash)
    if not reasons:
        return None
    record_refusal(session_id, reasons)
    detail = '; '.join(reasons)
    logger.warning('resume refused for %s (drift): %s', session_id, detail)
    return (f'session {session_id} was produced by a different build or tool contract; '
            f'resume refused ({REFUSAL_REASON}): {detail}')


def fork_compat_check(parent_receipt: Any, *, enabled: Optional[bool] = None) -> None:
    """Branch/fork pre-gate: raises ``RuntimeStoreError(REFUSAL_REASON)`` when the parent's
    stamped provenance drifted from this build (flag off → no-op)."""
    if not (compat_check_enabled() if enabled is None else enabled):
        return
    reasons = check_receipt_compat(parent_receipt)
    if not reasons:
        return
    session_id = parent_receipt.get('session_id', '') if isinstance(parent_receipt, dict) else ''
    record_refusal(session_id, reasons, extra={'via': 'fork'})
    logger.warning('fork refused for %s (drift): %s', session_id, '; '.join(reasons))
    from hermes_state_runtime import RuntimeStoreError

    raise RuntimeStoreError(REFUSAL_REASON)
