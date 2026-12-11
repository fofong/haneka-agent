"""Haneka Agent product entry point: pin an isolated data home before the engine boots.

Haneka Agent ships as a distribution of Hermes Agent. On a host that also runs a Hermes
install, an unpinned Haneka process would fall back to the shared ``~/.hermes`` home and
mix the two products' state. The ``haneka`` console script runs this module: with
neither ``HERMES_HOME`` nor ``HANEKA_HOME`` set, it pins Haneka's own ``~/.haneka`` home
(or the retired ``~/.hasu``/``~/.hetu`` home when that is already present, so existing
installs keep their data); any explicit pin by the caller (host runner, Haneka desktop)
is respected untouched. ``hermes_bootstrap`` then materializes ``HANEKA_HOME`` into
``HERMES_HOME`` for every reader downstream.

This module lives inside the ``hermes_cli`` package on purpose: the root-level
single-file modules are invisible to the editable-install finder (``setup.py``
derives ``py_modules`` only for the wheel build, which ``build_editable`` never
calls), so a root ``haneka_entry`` module broke ``uv pip install -e .`` with
``ModuleNotFoundError``. The root ``haneka_entry.py`` remains as a thin shim for
``python haneka_entry.py`` direct invocation.
"""

from __future__ import annotations

import os
from pathlib import Path

HANEKA_DEFAULT_HOME_DIRNAME = ".haneka"
_LEGACY_HOME_DIRNAMES = (".hasu", ".hetu")


def pin_default_haneka_home(environ: dict[str, str] | None = None) -> str | None:
    """Set ``HANEKA_HOME`` to the default Haneka home unless a home is already pinned.

    Returns the path pinned, or ``None`` when ``HERMES_HOME``/``HANEKA_HOME`` (or a
    retired ``HASU_HOME``/``HETU_HOME`` pin) was already set (the caller's pin wins).
    When a retired default home (``~/.hasu``/``~/.hetu``) already exists on disk and the
    new ``~/.haneka`` does not, the retired home is pinned so existing installs keep
    their data. Operates on *environ* (default: ``os.environ``) so tests can exercise
    it without touching the process environment.
    """
    env = os.environ if environ is None else environ
    if any(env.get(name, "").strip() for name in ("HERMES_HOME", "HANEKA_HOME", "HASU_HOME", "HETU_HOME")):
        return None
    home = Path.home()
    new_default = home / HANEKA_DEFAULT_HOME_DIRNAME
    pinned = new_default
    if not new_default.exists():
        for legacy in _LEGACY_HOME_DIRNAMES:
            legacy_path = home / legacy
            if legacy_path.exists():
                pinned = legacy_path
                break
    env["HANEKA_HOME"] = str(pinned)
    return str(pinned)


def main():
    pin_default_haneka_home()
    from hermes_cli.main import main as _cli_main

    return _cli_main()


if __name__ == "__main__":
    raise SystemExit(main())
