#!/usr/bin/env python3
"""Full-tree leak scanner for the hasu release (B6 open-source hygiene).

Scans every tracked-or-working-tree text file for internal identifiers that
must never appear in a public repo.  The identifier literals are masked here
on purpose and assembled in PATTERNS below, so this file stays clean even
though the scanner self-excludes:

  * internal LAN IP segments (192.168.x.x / 10.66.x.x)
  * internal fleet hostnames (h**t66 / h**t168 / h**t22 / vps***)
  * internal usernames (f***g / m***m / f**s family)
  * internal infrastructure domains (yun***living)
  * internal keychain service names (com.h***yun.* and any
    `security find-generic-password -s <internal-token>`)
  * token prefixes (cfat_..., sk-...)

Public brand domain ruling (2026-11-17): the brand domain used by shipped
product endpoints (feedback API, watermark) is PUBLIC and intentionally not
gated; the internal infrastructure domain stays gated.  See ALLOWLIST for
per-file exceptions with reasons.

Each hit is classified as:

  hasu_new             -- the hit line was ADDED in <base>..HEAD (the hasu
                          work). This is the release gate: any hit here fails
                          the scan (exit 1).
  upstream_preexisting -- the hit exists in the upstream baseline and was not
                          introduced by hasu. Listed for the record, does not
                          fail the scan (use --strict to fail on those too).

The scanner skips its own source file (it necessarily contains the patterns)
and any file passed via --exclude (glob relative to the scan root).

Usage:
  python3 tools/leak-scan.py [--root .] [--base f65e65a147] [--json out.json]
                             [--strict] [--exclude GLOB ...]

Exit codes:
  0  no hasu_new hits (and, unless --strict, no requirement on upstream hits)
  1  hasu_new hits found (or any hit found under --strict)
  2  usage / git error
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import subprocess
import sys
from pathlib import Path

# --------------------------------------------------------------------------
# Pattern set. Keep tokens assembled so this file cannot self-match on the
# hostname/username/domain literals (the scanner also self-excludes, but the
# belt-and-braces keeps any future report generated from these names clean).
# --------------------------------------------------------------------------
PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("internal-ip-192", re.compile(r"\b192\.168\.\d{1,3}\.\d{1,3}\b")),
    ("internal-ip-10-66", re.compile(r"\b10\.66\.\d{1,3}\.\d{1,3}\b")),
    (
        "internal-hostname",
        re.compile(r"\bho" + r"st(?:66|168|22)\b|\bvps" + r"173\b", re.IGNORECASE),
    ),
    (
        "internal-username",
        re.compile(r"\b(?:fo" + "fong|mam" + "hum|fo" + r"ors)\b"),
    ),
    (
        # The public brand domain is intentionally NOT gated here (shipped
        # product endpoints use it; ruling 2026-11-17).  The internal
        # infrastructure domain stays gated.
        "internal-domain",
        re.compile("yunnan" + "living", re.IGNORECASE),
    ),
    (
        "keychain-service",
        re.compile(
            r"com\.hon" + r"gyun[\w.\-]*"
            r"|security\s+find-generic-password\b[^\n]*-s\s+[\"']?"
            "(?:hon" + "gyun|yunnan" + "living|fo" + r"fong|mam" + "hum|fo" + r"ors)",
            re.IGNORECASE,
        ),
    ),
    ("token-cfat", re.compile(r"\b(?:cfat)_?[A-Za-z0-9_\-]{8,}")),
    ("token-sk", re.compile(r"\bsk-[A-Za-z0-9_\-]{6,}")),
]

SKIP_DIRS = {
    ".git",
    ".cache",
    "node_modules",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    "dist",
    "build",
    ".next",
    ".turbo",
}

# --------------------------------------------------------------------------
# Brand wordmark allowlist. "HongYun.Dev" / "HongYun.dev" (capitalised brand
# form) is the intentional public watermark shipped in the product (empty-chat
# intro + boot-failure screen), so it is allowed as a release artifact.
#
# Public brand domain ruling (2026-11-17, open-source prep): the brand
# domain is public -- it serves the shipped feedback endpoint and watermark --
# so it no longer appears in PATTERNS at all.  The internal infrastructure
# domain stays gated.
# --------------------------------------------------------------------------
BRAND_WORDMARK = re.compile(r"^HongYun\.[Dd]ev$")

# --------------------------------------------------------------------------
# Allowlist.  (file-glob, pattern, reason) triples: accepted hits that would
# otherwise fire, each with a stated reason.  Keep entries narrow -- one exact
# file + one pattern -- so the gate stays meaningful.
# --------------------------------------------------------------------------
ALLOWLIST: list[tuple[str, str, str]] = [
    (
        "plugin-catalog/qrblox.yaml",
        "token-sk",
        "API key prefix documentation text, not a credential",
    ),
    (
        "services/hasu-control-api/server.test.mjs",
        "token-sk",
        "redacted fake test fixture value",
    ),
    (
        "website/docs/user-guide/messaging/bluebubbles.md",
        "internal-ip-192",
        "generic example LAN address in user docs",
    ),
    (
        "hermes_cli/config_defaults.py",
        "internal-ip-192",
        "generic example LAN address in the BlueBubbles setup prompt; the line "
        "exists at the baseline commit and was only re-wrapped by a reformat, "
        "so line-diff attribution misreads it as hasu-new",
    ),
    (
        "website/docs/user-guide/messaging/matrix.md",
        "internal-ip-192",
        "generic example LAN address in user docs",
    ),
    (
        "website/i18n/zh-Hans/docusaurus-plugin-content-docs/current/user-guide/"
        "messaging/matrix.md",
        "internal-ip-192",
        "generic example LAN address in user docs",
    ),
]
SELF = Path(__file__).resolve()


def is_binary(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return b"\x00" in fh.read(8192)
    except OSError:
        return True


def mask(text: str, keep: int = 4) -> str:
    """Redact a matched token so the report itself stays leak-free."""
    text = text.strip()
    return (
        (text[:keep] + "*" * max(1, len(text) - keep))
        if len(text) > keep
        else text[0] + "*"
    )


def scan_tree(root: Path, excludes: list[str]):
    hits = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        # venv dirs come in any name (.venv, .venv-b1, venv-test...): prefix-match
        if any(part in SKIP_DIRS or part.startswith(".venv") for part in rel.parts):
            continue
        if any(fnmatch.fnmatch(str(rel), pat) for pat in excludes):
            continue
        if path.resolve() == SELF:
            continue
        if is_binary(path):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for name, rx in PATTERNS:
                for m in rx.finditer(line):
                    tok = m.group(0)
                    if name == "internal-domain" and BRAND_WORDMARK.match(tok):
                        continue
                    if any(
                        fnmatch.fnmatch(str(rel), a_file) and a_pat == name
                        for a_file, a_pat, _reason in ALLOWLIST
                    ):
                        continue
                    hits.append(
                        {
                            "file": str(rel),
                            "line": lineno,
                            "pattern": name,
                            "match": mask(tok),
                        }
                    )
    return hits


def baseline_files(root: Path, base: str) -> set[str]:
    """Files that already existed at the upstream baseline commit."""
    try:
        out = subprocess.run(
            ["git", "ls-tree", "-r", "--name-only", base],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except subprocess.CalledProcessError as exc:
        print(f"git ls-tree failed: {exc.stderr.strip()}", file=sys.stderr)
        sys.exit(2)
    return set(out.splitlines())


def added_lines(root: Path, base: str) -> dict[str, set[str]]:
    """Per-file set of stripped line texts added in base..HEAD."""
    try:
        diff = subprocess.run(
            ["git", "diff", f"{base}..HEAD", "-U0"],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except subprocess.CalledProcessError as exc:
        print(f"git diff failed: {exc.stderr.strip()}", file=sys.stderr)
        sys.exit(2)
    added: dict[str, set[str]] = {}
    cur = None
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            cur = line[6:]
            added.setdefault(cur, set())
        elif line.startswith("+") and not line.startswith("+++") and cur:
            added[cur].add(line[1:].strip())
    return added


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".", type=Path)
    ap.add_argument(
        "--base",
        default="f65e65a147",
        help="upstream baseline commit for hasu_new attribution",
    )
    ap.add_argument(
        "--json", type=Path, default=None, help="also write a machine-readable report"
    )
    ap.add_argument(
        "--strict", action="store_true", help="fail on upstream_preexisting hits too"
    )
    ap.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help="glob (rel. to root) to skip",
    )
    args = ap.parse_args()

    root = args.root.resolve()
    hits = scan_tree(root, args.exclude)
    added = added_lines(root, args.base)
    base_files = baseline_files(root, args.base)

    for h in hits:
        f = h["file"]
        if f not in base_files:
            # file introduced after the baseline (hasu work or untracked)
            h["class"] = "hasu_new"
        elif f in added and _line_of(root, f, h["line"]) in added[f]:
            # line added by hasu in a pre-existing file
            h["class"] = "hasu_new"
        else:
            h["class"] = "upstream_preexisting"

    hasu_new = [h for h in hits if h["class"] == "hasu_new"]
    pre = [h for h in hits if h["class"] == "upstream_preexisting"]

    by_pattern: dict[str, dict[str, int]] = {}
    for h in hits:
        d = by_pattern.setdefault(
            h["pattern"], {"hasu_new": 0, "upstream_preexisting": 0}
        )
        d[h["class"]] += 1

    print(f"leak-scan root={root} base={args.base}")
    print(
        f"total hits: {len(hits)}  hasu_new: {len(hasu_new)}  upstream_preexisting: {len(pre)}"
    )
    print()
    print(f"{'pattern':<22} {'hasu_new':>9} {'upstream':>9}")
    for name, counts in sorted(by_pattern.items()):
        print(f"{name:<22} {counts['hasu_new']:>9} {counts['upstream_preexisting']:>9}")
    print()
    if hasu_new:
        print("HANEKA-NEW HITS (release gate):")
        for h in hasu_new:
            print(f"  {h['file']}:{h['line']}  [{h['pattern']}]  {h['match']}")
    if pre:
        print(f"UPSTREAM PREEXISTING ({len(pre)} hits, listed for the record):")
        for h in pre:
            print(f"  {h['file']}:{h['line']}  [{h['pattern']}]  {h['match']}")

    if args.json:
        args.json.write_text(
            json.dumps(
                {
                    "base": args.base,
                    "total": len(hits),
                    "hasu_new": len(hasu_new),
                    "upstream_preexisting": len(pre),
                    "by_pattern": by_pattern,
                    "hits": hits,
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        print(f"\njson report -> {args.json}")

    if hasu_new or (args.strict and pre):
        print("\nRESULT: FAIL")
        return 1
    print("\nRESULT: PASS (hasu_new == 0)")
    return 0


_LINE_CACHE: dict[str, list[str]] = {}


def _line_of(root: Path, rel: str, lineno: int) -> str:
    lines = _LINE_CACHE.get(rel)
    if lines is None:
        try:
            lines = (
                (root / rel).read_text(encoding="utf-8", errors="replace").splitlines()
            )
        except OSError:
            lines = []
        _LINE_CACHE[rel] = lines
    idx = lineno - 1
    return lines[idx].strip() if 0 <= idx < len(lines) else ""


if __name__ == "__main__":
    sys.exit(main())
