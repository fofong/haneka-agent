"""Wire-protocol naming for Hasu agent: ``X-Hasu-*`` is canonical, ``X-Hermes-*`` is the legacy alias.

Rollout contract (product surface must not carry the old brand):

* **Servers** accept both spellings on inbound requests — ``X-Hasu-*`` preferred,
  ``X-Hermes-*`` as a compatibility fallback for older clients — via :func:`header_get`
  / :func:`header_getlist` / :func:`header_has`.
* **Response headers** are emitted as ``X-Hasu-*`` and twin-emitted with the legacy
  ``X-Hermes-*`` name via :func:`pair_legacy_headers`, so external consumers that read
  the old response header keep working.
* **Clients** (Desktop, web SPA, internal self-calls) send only ``X-Hasu-*``.

The same rename applies to the ``HERMES_DESKTOP_*`` launch environment: ``HASU_DESKTOP_*``
takes precedence and is bridged onto the legacy names by :func:`bridge_desktop_env` so
existing readers and launcher scripts (which still set the old names) keep working.

Stdlib only; safe to import from any entry point before heavier modules load.
"""

from __future__ import annotations

import os
from typing import Mapping, MutableMapping

HASU_PREFIX = "X-Hasu-"
LEGACY_PREFIX = "X-Hermes-"

HASU_DESKTOP_PREFIX = "HASU_DESKTOP_"
LEGACY_DESKTOP_PREFIX = "HERMES_DESKTOP_"


def wire_header(suffix: str) -> str:
    """Canonical wire name for a header suffix (``Session-Id`` -> ``X-Hasu-Session-Id``)."""
    return HASU_PREFIX + suffix


def legacy_header(suffix: str) -> str:
    """Legacy wire name kept for inbound compatibility and response twin-emission."""
    return LEGACY_PREFIX + suffix


def header_get(headers: Mapping[str, str], suffix: str, default: str = "") -> str:
    """Read ``X-Hasu-<suffix>``, falling back to legacy ``X-Hermes-<suffix>``.

    Works with any mapping with ``.get`` (Starlette ``Headers``, aiohttp ``CIMultiDict``,
    plain dicts of recorded headers). Header lookups on those mappings are case-insensitive.
    An empty/absent Hasu value falls through to the legacy name, matching the historical
    ``headers.get(name, "").strip()`` call sites where empty means "not sent".
    """
    value = headers.get(HASU_PREFIX + suffix)
    if value is None or value == "":
        value = headers.get(LEGACY_PREFIX + suffix)
    return value if value is not None else default


def header_getlist(headers, suffix: str) -> list:
    """All values of ``X-Hasu-<suffix>`` followed by legacy ``X-Hermes-<suffix>``.

    ``headers`` must expose ``getlist`` (Starlette ``Headers``). Hasu values lead so a
    client that sends both spellings cannot have the legacy one win.
    """
    values = list(headers.getlist(HASU_PREFIX + suffix))
    values.extend(headers.getlist(LEGACY_PREFIX + suffix))
    return values


def header_has(headers: Mapping[str, str], suffix: str) -> bool:
    """True when either spelling of ``X-Hasu-<suffix>`` is present."""
    return (HASU_PREFIX + suffix) in headers or (LEGACY_PREFIX + suffix) in headers


def pair_legacy_headers(headers: dict[str, str]) -> dict[str, str]:
    """Return a copy where every ``X-Hasu-*`` key gains its legacy ``X-Hermes-*`` twin.

    Used on responses only; an explicitly-set legacy key is never overwritten.
    """
    paired = dict(headers)
    for key, value in headers.items():
        if key.startswith(HASU_PREFIX):
            paired.setdefault(LEGACY_PREFIX + key[len(HASU_PREFIX) :], value)
    return paired


def bridge_desktop_env(
    environ: MutableMapping[str, str] | None = None,
) -> MutableMapping[str, str]:
    """Copy ``HASU_DESKTOP_*`` onto the legacy ``HERMES_DESKTOP_*`` names (new name wins).

    Call once at process entry (Python CLI) and in the Electron bootstrap so every
    existing ``HERMES_DESKTOP_*`` reader — and every child process spawned afterwards —
    sees one consistent value while launch scripts may set either spelling. Returns the
    (mutated) mapping for chaining/testing.
    """
    env = os.environ if environ is None else environ
    for key in [k for k in env if k.startswith(HASU_DESKTOP_PREFIX)]:
        env[LEGACY_DESKTOP_PREFIX + key[len(HASU_DESKTOP_PREFIX) :]] = env[key]
    return env
