"""Request-level tracing: turn -> LLM call -> tool call spans with real parentage.

The monitoring plane's health events are point-in-time; this module adds OTel-shaped spans.
``start_turn_trace`` brackets one agent turn (bound on the facade's token pattern, so every
exit path closes it), and :func:`traced_call` decorates the LLM/tool seams so their spans nest
under the turn even when a tool runs on a worker thread — the trace context rides on the agent
object, not only the contextvar. Records are content-free by construction: names, ids,
durations, statuses and a small allowlist of service attributes — never prompts, args, results
or token counts (usage analytics stay out of the monitoring plane).

Everything is inert until the emitter has a live subscriber (an OTLP endpoint the operator
configured — the opt-in gate); ``monitoring.trace.enabled: false`` switches tracing off even
then. Spans are emitted on exit as one ``trace_span`` record each; the OTLP exporter rebuilds
the parent linkage from the ids (OTel-shaped hex, so no translation table is needed).
"""

from __future__ import annotations

import functools
import logging
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Optional

from agent.monitoring.emitter import emit, get_emitter

logger = logging.getLogger(__name__)

_TRACE_ATTR = "_monitoring_trace"
_MAX_ATTRS = 8
_MAX_ATTR_CHARS = 120


@dataclass(frozen=True)
class SpanRef:
    """Immutable coordinates of an open span: where children attach."""

    trace_id: str   # 32-hex, OTel-shaped
    span_id: str    # 16-hex


_trace_ctx: ContextVar[Optional[SpanRef]] = ContextVar("monitoring_trace_ctx", default=None)


def _hex(nbytes: int) -> str:
    return os.urandom(nbytes).hex()


def tracing_enabled() -> bool:
    """Cheap hot-path gate: active only while a subscriber listens, unless explicitly disabled.

    The OTLP endpoint itself is the opt-in (no default destination ships);
    ``monitoring.trace.enabled: false`` is the operator's kill switch on top of it.
    """
    if not get_emitter().is_active():
        return False
    raw = os.environ.get("HERMES_TRACE")
    if raw is not None:
        return raw.strip().lower() not in {"", "0", "false", "no", "off"}
    try:
        from hermes_cli.config import load_config

        mon = (load_config() or {}).get("monitoring") or {}
        trace_cfg = mon.get("trace") if isinstance(mon, dict) else None
        value = (trace_cfg or {}).get("enabled", True)
    except Exception:
        return True
    if isinstance(value, str):
        return value.strip().lower() not in {"", "0", "false", "no", "off"}
    return bool(value)


def current_trace() -> Optional[SpanRef]:
    """The innermost open span on this thread, if any."""
    return _trace_ctx.get()


def _clean_attrs(attrs: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Scalar-only, bounded attribute set; anything unprintable or oversized is dropped, not coerced."""
    out: dict[str, Any] = {}
    for key, value in list((attrs or {}).items())[:_MAX_ATTRS]:
        if isinstance(value, (bool, int, float)):
            out[str(key)] = value
        elif isinstance(value, str):
            out[str(key)] = value[:_MAX_ATTR_CHARS]
    return out


@contextmanager
def trace_span(
    name: str, *, attrs: Optional[dict[str, Any]] = None, parent: Optional[SpanRef] = None,
) -> Iterator[Optional[SpanRef]]:
    """Bracket one span. No-op (yields None) while tracing is inert; never raises into the caller
    beyond what the body itself raises."""
    if not tracing_enabled():
        yield None
        return
    ref_parent = parent or _trace_ctx.get()
    trace_id = ref_parent.trace_id if ref_parent else _hex(16)
    ref = SpanRef(trace_id, _hex(8))
    token = _trace_ctx.set(ref)
    start = time.time_ns()
    status, error_type = "ok", ""
    try:
        yield ref
    except BaseException as exc:
        status, error_type = "error", type(exc).__name__
        raise
    finally:
        _trace_ctx.reset(token)
        emit({
            "event": "trace_span", "name": name,
            "trace_id": trace_id, "span_id": ref.span_id,
            "parent_span_id": ref_parent.span_id if ref_parent else "",
            "start_ns": start, "duration_ms": (time.time_ns() - start) / 1e6,
            "status": status, "error_type": error_type,
            "attrs": _clean_attrs(attrs),
        })


def start_turn_trace(agent: Any) -> Optional[tuple]:
    """Open the turn span: contextvar for same-thread children + a binding on the agent so
    worker-thread seams (parallel tools) still parent correctly. Returns the handle for
    :func:`end_turn_trace`, or None when inert."""
    if not tracing_enabled():
        return None
    ref = SpanRef(_hex(16), _hex(8))
    token = _trace_ctx.set(ref)
    previous = getattr(agent, _TRACE_ATTR, None)
    setattr(agent, _TRACE_ATTR, ref)
    return (token, ref, previous, time.time_ns())


def end_turn_trace(agent: Any, handle: Optional[tuple], outcome: str = "success") -> None:
    """Close the turn span with the turn's outcome label; tolerates a None handle (inert turns)."""
    if handle is None:
        return
    token, ref, previous, start = handle
    _trace_ctx.reset(token)
    try:
        if previous is None:
            delattr(agent, _TRACE_ATTR)
        else:
            setattr(agent, _TRACE_ATTR, previous)
    except (AttributeError, TypeError):
        pass
    emit({
        "event": "trace_span", "name": "agent.turn",
        "trace_id": ref.trace_id, "span_id": ref.span_id, "parent_span_id": "",
        "start_ns": start, "duration_ms": (time.time_ns() - start) / 1e6,
        "status": "ok" if outcome == "success" else "error", "error_type": "",
        "attrs": _clean_attrs({"outcome": outcome}),
    })


def traced_call(name: str, *, attrs_of: Optional[Callable[..., dict[str, Any]]] = None):
    """Decorator bracketing a seam function in a span parented to the agent's turn trace.

    ``attrs_of(*args, **kwargs)`` must be total and cheap; a raising attrs_of degrades to no
    attributes — a monitoring bug must never break the turn (the emitter's hot-path invariant).
    """
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            if not tracing_enabled():
                return fn(*args, **kwargs)
            agent = kwargs.get("agent", args[0] if args else None)
            parent = getattr(agent, _TRACE_ATTR, None) or _trace_ctx.get()
            attrs: dict[str, Any] = {}
            if attrs_of is not None:
                try:
                    attrs = attrs_of(*args, **kwargs)
                except Exception:
                    logger.debug("traced_call attrs failed", exc_info=True)
            with trace_span(name, attrs=attrs, parent=parent):
                return fn(*args, **kwargs)
        return wrapper
    return deco
