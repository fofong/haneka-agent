"""Publish the Haneka payload layout and repair all relocatable entry paths."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import subprocess
import tomllib

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.build.launchers import write_launchers

# Source namespaces this publisher may encounter: the upstream `hermes_cli`
# (fresh staging) and the previous fork publication `hetu_cli` (re-publish).
# Both fold into the single Haneka layout: payload root `haneka`, CLI package
# `haneka_cli`.
LEGACY_CLI_DIRS = ("hermes_cli", "hetu_cli")
LEGACY_PTH_GLOBS = ("*hermes-agent.pth", "*hetu-agent.pth", "*haneka-agent.pth")


def publish_haneka_payload(root: Path, source: Path | None = None) -> dict:
    """Run before the desktop stamp and signing, on an output-owned payload."""
    root = root.resolve()
    manifest_path = root / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    runtime = manifest["runtime"]
    old_repo = root / runtime["repoDir"]
    repo = root / "haneka"
    if old_repo != repo:
        if old_repo.exists():
            if repo.exists():
                raise ValueError("Haneka payload destination already exists")
            old_repo.rename(repo)
        elif not repo.exists():
            raise FileNotFoundError(f"payload repo dir missing: {old_repo}")
    cli = repo / "haneka_cli"
    for legacy_name in LEGACY_CLI_DIRS:
        legacy_cli = repo / legacy_name
        if legacy_cli.is_dir() and not legacy_cli.is_symlink():
            if cli.exists():
                raise ValueError("Haneka payload CLI destination already exists")
            legacy_cli.rename(cli)
    if not cli.is_dir():
        raise ValueError("payload CLI source is missing")
    if source is not None:
        from scripts.bundles.payload import INERT_SNAPSHOT_DIRS

        source = source.resolve()
        before = tomllib.loads((repo / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        after = tomllib.loads((source / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        if (repo / "uv.lock").read_bytes() != (source / "uv.lock").read_bytes() or any(
            before.get(key) != after.get(key) for key in ("dependencies", "optional-dependencies", "requires-python")
        ):
            raise ValueError("dependency graph changed; rebuild the payload environment before publication")
        tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=source).decode().split("\0")
        for relative in filter(None, tracked):
            path = Path(relative)
            if path.parts[0] in (*INERT_SNAPSHOT_DIRS, ".git", ".venv", ".cache", ".omx", ".ai_runtime"):
                continue
            original = source / path
            if not original.is_file() or original.is_symlink():
                continue
            destination = repo / relative.replace("hermes_cli/", "haneka_cli/")
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(original, destination)
    # Rewrite only first-party source, never the dependency store or binary assets.
    for path in repo.rglob("*"):
        if path.is_symlink() or not path.is_file() or path.suffix not in {
            ".py", ".toml", ".json", ".pth", ".sh", ".ps1", ".cmd", ".txt",
        }:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeError:
            continue
        updated = text.replace("hermes_cli", "haneka_cli").replace("hetu_cli", "haneka_cli")
        if updated != text:
            path.write_text(updated, encoding="utf-8")
    # Old desktop ticket helpers and extensions may still import these namespaces.
    # The actual source and all generated entrypoints use haneka_cli.
    for legacy_name in LEGACY_CLI_DIRS:
        legacy_cli = repo / legacy_name
        if legacy_cli.is_symlink():
            legacy_cli.unlink()  # stale link from a previous publication (may dangle)
        if not legacy_cli.exists():
            legacy_cli.symlink_to("haneka_cli", target_is_directory=True)
    for cache in repo.rglob("__pycache__"):
        if cache.is_dir() and not cache.is_symlink():
            shutil.rmtree(cache)
    site = root / runtime["sitePackages"]
    for path in site.glob("__editable__*hermes_agent*"):
        if path.is_file():
            path.unlink()
    for path in site.glob("__editable__*hetu_agent*"):
        if path.is_file():
            path.unlink()
    for path in (root / "uv-cache").rglob("*"):
        if path.is_symlink() and not path.exists() and "__editable__" in path.name:
            path.unlink()
    for pattern in LEGACY_PTH_GLOBS:
        for path in site.glob(pattern):
            path.unlink()
    (site / "haneka.pth").write_text(os.path.relpath(repo, site) + "\n", encoding="utf-8")
    # uv's relocatable script bodies already use sibling python; the editable
    # finder and pyvenv home were the remaining absolute build-host bindings.
    cfg = root / manifest["venv"] / "pyvenv.cfg"
    if cfg.exists():
        lines = [line for line in cfg.read_text(encoding="utf-8").splitlines()
                 if line.partition("=")[0].strip() not in {
                     "home", "executable", "base-executable", "base-prefix", "base-exec-prefix", "command",
                 }]
        home = os.path.relpath((root / runtime["storePython"]).parent, cfg.parent)
        cfg.write_text(f"home = {home}\n" + "\n".join(lines) + "\n", encoding="utf-8")
    venv_bin = root / manifest["venv"] / ("Scripts" if manifest["target"].startswith("win32") else "bin")
    for path in venv_bin.iterdir():
        if path.is_symlink() or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeError:
            continue
        updated = text.replace("hermes_cli", "haneka_cli").replace("hetu_cli", "haneka_cli")
        if updated != text:
            path.write_text(updated, encoding="utf-8")
    project = tomllib.loads((repo / "pyproject.toml").read_text(encoding="utf-8"))
    entries = project["project"]["scripts"]
    entries["haneka"] = "haneka_cli.main:main"
    entries["haneka-agent"] = entries.get("hermes-agent", "agent.legacy_cli:main")
    entries["haneka-acp"] = entries.get("hermes-acp", "acp_adapter.entry:main")
    commands = write_launchers(root, entries, python=runtime["storePython"],
                               repo="haneka", site=runtime["sitePackages"], target=manifest["target"])
    runtime["repoDir"] = manifest["repo"] = "haneka"
    runtime["commands"] = commands
    # Preserve the desktop launch contract while directing it to Haneka commands.
    for legacy, canonical in (("hermes", "haneka"), ("hermes-agent", "haneka-agent"),
                              ("hermes-acp", "haneka-acp"), ("hetu", "haneka"),
                              ("hetu-agent", "haneka-agent"), ("hetu-acp", "haneka-acp")):
        runtime["commands"][legacy] = commands[canonical]
    manifest["launchers"] = list(entries)
    if source is not None:
        from pm.lock import Facts
        from pm.packages import Venv

        features = json.loads((root / "enabled-features.json").read_text(encoding="utf-8"))["extras"]
        Facts(root / runtime["toolsDir"] / "facts.json").record_state(
            "venv", Venv(repo).expected_stamp(features, plugin_dirs=[]), features)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("payload", type=Path)
    parser.add_argument("--source", type=Path)
    args = parser.parse_args()
    publish_haneka_payload(args.payload, args.source)
