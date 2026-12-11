"""Failure classification that decides whether a dead run is worth resuming (HANEKA B3b / D2b).

Pure functions only: no clock, no I/O, no config reads. ``classify_failure`` maps an error
signature (plus the executor's exit reason and the configured timeout, when known) onto a
closed kind set with a resume verdict and a fixed backoff ladder. The keyword table is
ordered most-specific first — a 429 body that also mentions "connection" is a rate limit,
not a transient network blip.

Verdicts: ``transient`` / ``rate_limit`` / ``model_unavailable`` and the ``unknown``
fallback are resumable (retry with backoff); ``auth`` / ``config`` / ``context_overflow``
need a human or a re-plan, so retrying would just burn the ladder.

Consumers: ``cron.missed_runs`` stamps a compact ``resume_hint`` onto every ``missed``
ledger row it books (hint only — nothing here dispatches a retry; see cron/README.md).
"""

from __future__ import annotations

import re
from typing import Any, Optional

BACKOFF_S = (60, 240, 960)
MAX_ATTEMPTS = 3

# Ordered most-specific first; the first bucket whose any keyword appears wins.
_SIGNATURES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "context_overflow",
        (
            "context_overflow",
            "context length",
            "context_length_exceeded",
            "maximum context",
            "prompt is too long",
            "payload_too_large",
            "long_context_tier",
            "context window",
        ),
    ),
    (
        "auth",
        (
            "401",
            "unauthorized",
            "invalid api key",
            "invalid_api_key",
            "authentication",
            "auth_permanent",
            "expired token",
            "invalid token",
            "permission denied",
            "403",
        ),
    ),
    (
        "rate_limit",
        (
            "429",
            "rate limit",
            "rate_limit",
            "too many requests",
            "quota exceeded",
            "retry-after",
            "retry after",
        ),
    ),
    (
        "config",
        (
            "config",
            "invalid model",
            "unknown model",
            "model_not_found",
            "missing required",
            "validation error",
            "invalid schedule",
            "schema",
            "not configured",
        ),
    ),
    (
        "model_unavailable",
        (
            "model unavailable",
            "no available model",
            "service unavailable",
            "503",
            "overloaded",
            "capacity",
            "model is not available",
        ),
    ),
    (
        "transient",
        (
            "timeout",
            "timed out",
            "connection reset",
            "connection refused",
            "econnreset",
            "econnrefused",
            "network",
            "dns",
            "temporarily",
            "502",
            "504",
            "bad gateway",
            "gateway timeout",
            "broken pipe",
            "eof occurred",
            "ssl",
            "connection error",
            "killed",
            "oom",
            "out of memory",
        ),
    ),
)

# Kinds that must NOT be retried automatically — the failure will reproduce verbatim.
_NON_RESUMABLE = frozenset({"auth", "config", "context_overflow"})

# exit_reason values (executor vocabulary) that pin a kind regardless of error text.
_EXIT_REASON_KINDS = {
    "timeout": "transient",
    "timed_out": "transient",
    "killed": "transient",
    "context_overflow": "context_overflow",
    "rate_limited": "rate_limit",
    "auth": "auth",
    "auth_permanent": "auth",
    "config_error": "config",
    "model_unavailable": "model_unavailable",
}


def _matches(text: str, keyword: str) -> bool:
    """Substring match; bare HTTP codes need word boundaries (``429`` must not hit ``14290``)."""
    if keyword.isdigit():
        return re.search(rf"(?<!\d){re.escape(keyword)}(?!\d)", text) is not None
    return keyword in text


def classify_failure(
    error: Any,
    exit_reason: Optional[str] = None,
    timeout_s: Optional[float] = None,
) -> dict[str, Any]:
    """Classify one failure into ``{kind, resumable, backoff_s, max_attempts}``.

    ``error`` is free-form text (exception string, stderr tail, ledger ``error`` column);
    anything non-string is stringified, ``None``/empty classifies as ``unknown``.
    ``exit_reason`` (when the executor reports one) outranks the keyword scan for the
    reasons it knows. ``timeout_s`` is carried through for callers that want to scale the
    first backoff rung; the ladder itself stays fixed at 60/240/960s, 3 attempts.
    """
    text = str(error or "").lower()
    reason = str(exit_reason or "").strip().lower()

    kind = _EXIT_REASON_KINDS.get(reason)
    if kind is None:
        for candidate, keywords in _SIGNATURES:
            if any(_matches(text, word) for word in keywords):
                kind = candidate
                break
    if kind is None:
        kind = "unknown"

    result: dict[str, Any] = {
        "kind": kind,
        "resumable": kind not in _NON_RESUMABLE,
        "backoff_s": list(BACKOFF_S),
        "max_attempts": MAX_ATTEMPTS,
    }
    if timeout_s is not None:
        try:
            result["timeout_s"] = float(timeout_s)
        except (TypeError, ValueError):
            pass
    return result


def format_resume_hint(classification: dict[str, Any]) -> str:
    """One-line compact hint for ledger ``detail`` text: ``kind=``/``resumable=``/``backoff=``/``attempts=``."""
    backoff = "/".join(str(int(s)) for s in classification.get("backoff_s", BACKOFF_S))
    return (
        f"resume_hint kind={classification.get('kind', 'unknown')} "
        f"resumable={'true' if classification.get('resumable') else 'false'} "
        f"backoff={backoff} attempts={classification.get('max_attempts', MAX_ATTEMPTS)}"
    )
