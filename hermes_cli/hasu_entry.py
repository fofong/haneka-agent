"""HaSu product entry point: pin an isolated data home before the engine boots.

HaSu ships as a distribution of Hasu agent. On a host that also runs a Hasu
install, an unpinned HaSu process would fall back to the shared ``~/.hermes`` home
and mix the two products' state. The ``hasu`` console script runs this module: with
neither ``HERMES_HOME`` nor ``HASU_HOME`` set, it pins HaSu's own ``~/.hasu`` home;
any explicit pin by the caller (host runner, HaSu desktop) is respected untouched.
``hermes_bootstrap`` then materializes ``HASU_HOME`` into ``HERMES_HOME`` for every
reader downstream.

This module lives inside the ``hermes_cli`` package on purpose: the root-level
single-file modules are invisible to the editable-install finder (``setup.py``
derives ``py_modules`` only for the wheel build, which ``build_editable`` never
calls), so a root ``hasu_entry`` module broke ``uv pip install -e .`` with
``ModuleNotFoundError``. The root ``hasu_entry.py`` remains as a thin shim for
``python hasu_entry.py`` direct invocation.
"""

from __future__ import annotations

import os
from pathlib import Path

HASU_DEFAULT_HOME_DIRNAME = ".hasu"


def pin_default_hasu_home(environ: dict[str, str] | None = None) -> str | None:
    """Set ``HASU_HOME`` to the default HaSu home unless a home is already pinned.

    Returns the path pinned, or ``None`` when ``HERMES_HOME``/``HASU_HOME`` was already
    set (the caller's pin wins). Operates on *environ* (default: ``os.environ``) so
    tests can exercise it without touching the process environment.
    """
    env = os.environ if environ is None else environ
    if env.get("HERMES_HOME", "").strip() or env.get("HASU_HOME", "").strip():
        return None
    pinned = str(Path.home() / HASU_DEFAULT_HOME_DIRNAME)
    env["HASU_HOME"] = pinned
    return pinned


def main():
    pin_default_hasu_home()
    from hermes_cli.main import main as _cli_main

    return _cli_main()


if __name__ == "__main__":
    raise SystemExit(main())
