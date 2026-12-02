"""Seal a local Haneka macOS app after assembly, with final payload tool hashes."""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.bundles.payload import rehash_tools
from scripts.bundles.compact_haneka_macos import deduplicate_bundle


def seal(app: Path) -> None:
    app = app.resolve(strict=True)
    entitlements = ROOT / "apps/desktop/electron/entitlements.mac.plist"
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", "--entitlements", str(entitlements), str(app)], check=True)
    payload = app / "Contents/Resources/agent-payload"
    rehash_tools(payload)
    subprocess.run(["codesign", "--force", "--sign", "-", "--entitlements", str(entitlements), str(app)], check=True)
    print(f"content-preserving bundle dedup: {deduplicate_bundle(app)}")
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    seal(parser.parse_args().app)
