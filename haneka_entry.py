"""Thin shim over ``hermes_cli.haneka_entry`` — the real module lives in the package.

The ``haneka`` console script entry point is ``hermes_cli.haneka_entry:main``: root
single-file modules are invisible to the editable-install finder (``setup.py``
derives ``py_modules`` only for the wheel build, which ``build_editable`` never
calls), so declaring ``haneka = "haneka_entry:main"`` broke ``uv pip install -e .``
with ``ModuleNotFoundError``. This file stays only so ``python haneka_entry.py``
from a source checkout keeps working; all logic lives in the package module.
"""

from __future__ import annotations

from hermes_cli.haneka_entry import (
    HANEKA_DEFAULT_HOME_DIRNAME,
    main,
    pin_default_haneka_home,
)

if __name__ == "__main__":
    raise SystemExit(main())
