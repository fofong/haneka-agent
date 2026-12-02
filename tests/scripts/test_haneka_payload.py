"""The renamed payload must launch after copying to a different install path."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from scripts.bundles.haneka_payload import publish_haneka_payload


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX relocation launcher")
def test_haneka_payload_survives_move_and_preserves_home(tmp_path):
    root = tmp_path / "build"
    cli = root / "hermes-agent/hermes_cli"
    cli.mkdir(parents=True)
    (cli / "__init__.py").write_text("", encoding="utf-8")
    (cli / "helper.py").write_text("value = 'running'\n", encoding="utf-8")
    (cli / "main.py").write_text(
        "import os\nfrom hermes_cli.helper import value\n"
        "def main():\n print(value, __file__, os.environ['HERMES_HOME'])\n", encoding="utf-8")
    (root / "hermes-agent/pyproject.toml").write_text(
        '[project]\n[project.scripts]\nhermes="hermes_cli.main:main"\n', encoding="utf-8")
    site = root / "venv/lib/site-packages"
    site.mkdir(parents=True)
    (site / "__editable___hermes_agent_finder.py").write_text("raise RuntimeError('stale path')", encoding="utf-8")
    cache = root / "uv-cache/archive-v0/project"
    cache.mkdir(parents=True)
    (cache / "__editable___hermes_agent_finder.py").symlink_to("../../../venv/lib/site-packages/__editable___hermes_agent_finder.py")
    (root / "venv/bin").mkdir()
    (root / "venv/pyvenv.cfg").write_text("home = /old/build/tools\nversion = 3.14\n", encoding="utf-8")
    python = root / "tools/bin/python"
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    manifest = {"repo": "hermes-agent", "venv": "venv", "target": "darwin-arm64", "runtime": {
        "repoDir": "hermes-agent", "storePython": "tools/bin/python", "sitePackages": "venv/lib/site-packages",
    }}
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    publish_haneka_payload(root)
    publish_haneka_payload(root)
    installed = tmp_path / "Applications/Haneka Agent.app/payload"
    installed.parent.mkdir(parents=True)
    shutil.move(root, installed)
    env = {key: value for key, value in os.environ.items() if key not in {"HERMES_HOME", "HANEKA_HOME", "PYTHONPATH"}}
    env["HANEKA_HOME"] = str(tmp_path / "profile")
    result = subprocess.run([str(installed / "bin/haneka")], env=env, capture_output=True, text=True, check=True)
    assert "running" in result.stdout
    assert str(installed / "haneka/haneka_cli/main.py") in result.stdout
    assert env["HANEKA_HOME"] in result.stdout
    assert not list((installed / "venv/lib/site-packages").glob("__editable__*hermes_agent*"))
    assert not any(p.is_symlink() and not p.exists() for p in (installed / "uv-cache").rglob("*"))
    assert "home = ../tools/bin" in (installed / "venv/pyvenv.cfg").read_text(encoding="utf-8")
    assert json.loads((installed / "manifest.json").read_text(encoding="utf-8"))["runtime"]["commands"]["hermes"] == "bin/haneka"
