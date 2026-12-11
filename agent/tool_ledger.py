"""Tool-ledger wiring: books every side-effect-capable tool call in the durable effect ledger
(:mod:`agent.effect_ledger`) and turns booked rows into EVIDENCE-BASED orphan-recovery verdicts
when a killed run resumes.

Absorbed (requirements-level, cleanroom) from the 2026-12 external-agent study
``~/deploy/agent-mechanism-research/docs/ABSORPTION_MATRIX.md``: every surveyed harness
(DeerFlow, DeepAgents, Goose, Letta Code, OpenHands, Hermes) synthesizes a synthetic receipt for
dangling tool calls on resume, but the verdict is a NAME HEURISTIC ("this tool may have side
effects, so the effect is UNKNOWN") — none of them books per-call execution evidence, so the model
is always told "unknown, go inspect the world". This module closes that gap: the verdict becomes
evidence-based (CONFIRMED with the recorded result replayed / UNCERTAIN with ledger evidence /
no-record), and a re-dispatched call whose effect is CONFIRMED replays the recorded result
instead of touching the world a second time.

Modes (config ``agent.tool_ledger`` or env ``HERMES_TOOL_LEDGER_MODE``; default ``off``):
  off     no writes, no verdicts — byte-identical replay behaviour (code default).
  shadow  books rows and logs what a verdict WOULD say; replay text unchanged (zero behaviour
          change — the ADR-SF-001 shadow stage).
  on      verdicts replace the name-heuristic orphan notices; CONFIRMED replays the recorded
          result; unresolved outcomes are held, never blind-replayed.

Identity is ``(tool_call_id, tool_name)``: provider call ids are globally unique per call, so a
resume re-dispatch of the same call hits the same row, while an intentional repeat (the model
deliberately re-issuing a similar call) gets a fresh call id and runs normally — the ledger never
holds back a deliberate second action. Arguments are booked for forensics but are NOT part of the
identity, because plugin modify-hooks rewrite args after booking and the persisted replay carries
the pre-modify bytes.

Every entry point is fail-open: a ledger storage error degrades to today's name-heuristic
behaviour, it never blocks a tool call and never crashes a resume.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Callable, Optional

from agent import effect_ledger as el
from tools.results import tool_may_have_side_effect

logger = logging.getLogger(__name__)

_MODES = ("off", "shadow", "on")
_MODE_ALIASES = {"true": "on", "1": "on", "yes": "on", "false": "off", "0": "off", "no": "off"}
_MAX_REPLAY_CHARS = 64_000


def mode() -> str:
    """``HERMES_TOOL_LEDGER_MODE`` > config ``agent.tool_ledger`` > ``off``; invalid values fail
    pure (``off``) with a warning — an unparseable gate must never change replay behaviour."""
    raw: Any = os.environ.get("HERMES_TOOL_LEDGER_MODE")
    if raw is None:
        try:
            from hermes_cli.config import load_config

            raw = ((load_config() or {}).get("agent") or {}).get("tool_ledger", "off")
        except Exception:
            return "off"
    value = str(raw or "").strip().lower()
    if value in _MODES:
        return value
    if value in _MODE_ALIASES:
        return _MODE_ALIASES[value]
    if value:
        logger.warning("tool_ledger: unrecognised mode %r; running off", raw)
    return "off"


def effect_id_for(call_id: str, tool_name: str) -> str:
    """Ledger identity for one call: ``(call_id, tool_name)`` — see module docstring."""
    return el.compute_effect_id(f"call:{call_id}", tool_name, "")


# --- dispatch booking (called from agent.tool_executor._dispatch_authorized_once) -----------------


def book_begin(ref: Any) -> dict[str, Any]:
    """Book the intent for one side-effect-capable call BEFORE it touches the world.

    Returns ``{"kind": ...}``:
      skip     mode off / read-only tool / no call id / ledger error — run normally, unbooked;
      execute  intent booked and claimed; ``token`` must be passed to :func:`book_end`/`book_fail`;
      replay   (mode on) this exact call already CONFIRMED earlier — ``result`` is the recorded
               payload; the executor must NOT run again;
      held     (mode on) an earlier attempt of this exact call is uncertain/paused/in-flight —
               reconcile, never blind-replay.
    """
    if mode() == "off":
        return {"kind": "skip"}
    call_id = str(getattr(ref, "call_id", "") or "")
    name = str(getattr(ref, "name", "") or "")
    if not call_id or not name or not tool_may_have_side_effect(name):
        return {"kind": "skip"}
    try:
        effect_id = effect_id_for(call_id, name)
        decision = el.record_intent(
            effect_id=effect_id,
            tool_name=name,
            args_hash=el.hash_args(getattr(ref, "args", None)),
            task_id=f"call:{call_id}",
        )
        if decision == "execute":
            fence = el.claim(effect_id)
            if fence is None:
                return {"kind": "held", "effect_id": effect_id}
            return {"kind": "execute", "token": (effect_id, fence)}
        if decision == "skip_confirmed":
            if mode() == "on":
                stored = (el.get_effect(effect_id) or {}).get("result")
                result = json.loads(stored) if stored else None
                return {"kind": "replay", "result": result}
            logger.info("tool_ledger shadow: call %s (%s) already CONFIRMED; on-mode would replay", call_id, name)
            return {"kind": "skip"}
        # hold_uncertain / hold_paused / in_flight
        if mode() == "on":
            return {"kind": "held", "effect_id": effect_id}
        logger.info("tool_ledger shadow: call %s (%s) held as %s; on-mode would hold", call_id, name, decision)
        return {"kind": "skip"}
    except Exception:
        logger.warning("tool_ledger: book_begin failed for %s; running unbooked", name, exc_info=True)
        return {"kind": "skip"}


def book_end(token: Optional[tuple], result: Any) -> None:
    """Book CONFIRMED after the executor returned (its own success is the probe; tools with an
    independent queryable effect can pass ``verify`` through ``run_guarded`` later)."""
    if not token:
        return
    try:
        effect_id, fence = token
        try:
            payload = json.dumps(result)
        except (TypeError, ValueError):
            payload = None
        if payload is not None and len(payload) > _MAX_REPLAY_CHARS:
            payload = None  # oversized results stay confirmed but non-replayable
        el.mark_confirmed(effect_id, fence, receipt="executor-success", result=payload)
    except Exception:
        logger.warning("tool_ledger: book_end failed", exc_info=True)


def book_fail(token: Optional[tuple], exc: BaseException) -> None:
    """Book UNCERTAIN when the executor raised: the world may already have moved."""
    if not token:
        return
    try:
        effect_id, fence = token
        el.mark_uncertain(effect_id, fence, error=f"{type(exc).__name__}: {exc}")
    except Exception:
        logger.warning("tool_ledger: book_fail failed", exc_info=True)


# --- resume verdicts (consumed by agent.replay_cleanup) --------------------------------------------


def verdict(call_id: str, tool_name: str) -> Optional[dict[str, Any]]:
    """Evidence-based orphan verdict for one interrupted/dangling call, or ``None`` when the
    ledger must not speak (mode off/shadow — callers keep the name-heuristic text).

    Dispositions: ``confirmed`` (effect landed; ``result`` may carry the recorded payload),
    ``uncertain`` (``evidence`` says why), ``none-recorded`` (no intent was ever booked — the
    process died before the pre-write, so the call did not run), ``in-flight`` (owner still
    alive — conservative unknown).
    """
    if mode() != "on":
        return None
    try:
        row = el.get_effect(effect_id_for(call_id, tool_name))
    except Exception:
        logger.warning("tool_ledger: verdict lookup failed", exc_info=True)
        return None
    if row is None:
        return {"disposition": "none-recorded"}
    state = row["state"]
    if state == "confirmed":
        stored = row.get("result")
        try:
            decoded = json.loads(stored) if stored else None
        except ValueError:
            decoded = stored
        return {"disposition": "confirmed", "result": decoded}
    if state in ("uncertain", "paused"):
        return {"disposition": "uncertain", "evidence": row.get("last_error") or "outcome unresolved"}
    # intent / executing: only a PROVED-dead owner turns this into uncertain (effect_ledger stance:
    # inability to prove death never rewrites state).
    if el._owner_alive(row.get("owner_pid"), row.get("owner_started_at")):
        return {"disposition": "in-flight"}
    return {"disposition": "uncertain", "evidence": "owner died mid-effect (proved gone)"}


def default_verdict_provider() -> Optional[Callable[[str, str], Optional[dict[str, Any]]]]:
    """Verdict callable for the replay sanitizers, or ``None`` when the ledger must stay silent."""
    return verdict if mode() == "on" else None
