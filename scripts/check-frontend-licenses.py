#!/usr/bin/env python3
"""Fail when a frontend asset or dependency ships without a licence story.

MIT covers *our* code. It says nothing about the fonts, icons and animation
library the renderer bundles, and those are the pieces that actually carry
third-party obligations: a commercial font redistributed without a webfont
licence is infringement no matter what the repo's LICENSE says.

This guard turns that into an assertion instead of a memory:

  R1  every font file under ``scan_roots`` is listed in ``licenses/font-manifest.json``
      (a new font dropped into the tree without a licence entry fails the build)
  R2  an entry claiming ``cleared`` must point at evidence files that exist
  R3  each cleared OFL face must point directly to its licence text
  R4  ``needs-license`` / ``needs-evidence`` entries are reported as debt —
      advisory by default, blocking under ``--strict`` (release gate)
  R5  no copyleft package name appears in a frontend manifest
  R6  every documented licence exception is still *described* in
      ``FRONTEND_ASSET_LICENSES.md`` (deleting the prose deletes the defence)
  R7  the desktop builder still ships LICENSE / NOTICE / THIRD_PARTY_LICENSES.md
      into the packaged app (MIT clause: the notice travels with the copy)

``--selftest`` plants each violation in memory and asserts the guard catches it,
so a future edit that neuters a rule is caught by the same run.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MANIFEST = REPO / "licenses" / "font-manifest.json"
LEDGER = REPO / "FRONTEND_ASSET_LICENSES.md"
BUILDER = REPO / "apps/desktop/electron-builder.config.cjs"
FRONTEND_MANIFESTS = [
    "apps/desktop/package.json",
    "web/package.json",
    "apps/shared/package.json",
]

FONT_EXTS = {".woff2", ".woff", ".ttf", ".otf"}
SKIP_DIRS = {
    "node_modules",
    "dist",
    "dist-webapp",
    "release",
    ".venv",
    "build",
    ".git",
    "agent-payload",
}
OPEN_SOURCE_IDS = {
    "MIT",
    "MIT-0",
    "Apache-2.0",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "ISC",
    "0BSD",
    "CC0-1.0",
    "OFL-1.1",
    "BlueOak-1.0.0",
    "Unlicense",
    "Zlib",
    "Python-2.0",
    "MPL-2.0",
    "CC-BY-4.0",  # file-level obligations, documented rather than forbidden
}
# Packages whose licence is not plain-permissive and therefore needs a paragraph
# in the ledger to stay allowed.
DOCUMENTED_EXCEPTIONS = {
    "gsap": "GSAP Standard (No Charge) License",
    "@novnc/novnc": "MPL-2.0",
    "@vscode/codicons": "CC-BY-4.0",
    "@nous-research/ui": "MIT code, third-party fonts",
}
# Copyleft names that must never appear in a frontend manifest.
FORBIDDEN_FRONTEND = {
    "gsap-plugins-member",
    "ffmpeg-static",
    "chromaprint-js",
    "jsmind",
    "cheerio-with-gpl",
    "tableau",
    "dhtmlx-gsuite",
}
SHIPPED_NOTICES = ["LICENSE", "NOTICE", "THIRD_PARTY_LICENSES.md"]


def _load_manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def _font_files(roots: list[str]) -> list[str]:
    found: list[str] = []
    for root in roots:
        base = REPO / root
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if path.suffix.lower() not in FONT_EXTS or not path.is_file():
                continue
            if SKIP_DIRS & set(path.relative_to(REPO).parts):
                continue
            found.append(path.relative_to(REPO).as_posix())
    return found


# ---------------------------------------------------------------- rules
def check_font_coverage(disk: list[str], manifest: dict) -> list[str]:
    """R1: every font on disk is declared."""
    listed = {e["path"] for e in manifest["fonts"]}
    return [
        f"R1 untracked-by-manifest font: {p} (add it to licenses/font-manifest.json)"
        for p in disk
        if p not in listed
    ]


def check_evidence(entries: list[dict]) -> list[str]:
    """R2: a cleared entry must have evidence that exists."""
    out: list[str] = []
    for e in entries:
        if e["status"] != "cleared":
            continue
        if not e.get("evidence"):
            out.append(f"R2 {e['path']}: status=cleared but no evidence path")
        for ev in e.get("evidence", []):
            if not (REPO / ev).is_file():
                out.append(f"R2 {e['path']}: evidence missing on disk: {ev}")
    return out


def check_ofl_text(entries: list[dict]) -> list[str]:
    """R3: require OFL text in the font's own evidence."""
    out: list[str] = []
    for e in entries:
        if "OFL" not in e["license"] or e["status"] != "cleared":
            continue
        if not any(
            path.suffix.lower() == ".txt"
            and path.is_file()
            and "SIL Open Font License" in path.read_text(encoding="utf-8", errors="replace")
            for path in (REPO / name for name in e.get("evidence", []))
        ):
            out.append(f"R3 {e['path']}: OFL text missing from declared evidence")
    return out


def check_debt(entries: list[dict]) -> list[str]:
    """R4: outstanding licence debt (strict mode only)."""
    return [
        f"R4 {e['path']}: {e['license']} — {e['note']}"
        for e in entries
        if e["status"] in ("needs-license", "needs-evidence")
    ]


def check_dep_names(deps: set[str]) -> list[str]:
    """R5: a copyleft package name must not be a frontend dependency."""
    return [
        f"R5 {name} is a copyleft package and must not be a frontend dependency"
        for name in sorted(deps & FORBIDDEN_FRONTEND)
    ]


def check_frontend_manifests(paths: list[str]) -> list[str]:
    """R5 + R6: no copyleft name, and every exception is still documented."""
    out: list[str] = []
    deps: set[str] = set()
    for rel in paths:
        p = REPO / rel
        if not p.is_file():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            out.append(f"R5 {rel}: unparseable package.json")
            continue
        deps |= set(
            {**data.get("dependencies", {}), **data.get("optionalDependencies", {})}
        )
    out += check_dep_names(deps)
    ledger = LEDGER.read_text(encoding="utf-8") if LEDGER.is_file() else ""
    for name, why in DOCUMENTED_EXCEPTIONS.items():
        if name in deps and name not in ledger:
            out.append(
                f"R6 {name} ({why}) is a dependency but is no longer described in {LEDGER.name}"
            )
    return out


def check_packaging(builder_text: str) -> list[str]:
    """R7: the packaged app must carry the notices."""
    out: list[str] = []
    for notice in SHIPPED_NOTICES:
        if not re.search(rf"to:\s*['\"]{re.escape(notice)}['\"]", builder_text):
            out.append(
                f"R7 electron-builder no longer ships {notice} into the app resources"
            )
    return out


def run(manifest: dict) -> tuple[list[str], list[str]]:
    entries = manifest["fonts"]
    violations = [
        *check_font_coverage(_font_files(manifest.get("scan_roots", [])), manifest),
        *check_evidence(entries),
        *check_ofl_text(entries),
        *check_frontend_manifests(FRONTEND_MANIFESTS),
        *check_packaging(
            BUILDER.read_text(encoding="utf-8") if BUILDER.is_file() else ""
        ),
    ]
    return violations, check_debt(entries)


# ---------------------------------------------------------------- selftest
def selftest() -> int:
    """Plant each violation in memory; assert the guard sees it, and sees nothing
    on the clean fixture."""
    clean_font = "web/public/fonts-terminal/JetBrainsMono-Regular.woff2"
    clean = [
        {
            "path": clean_font,
            "family": "JetBrains Mono",
            "foundry": "JetBrains",
            "license": "OFL-1.1",
            "status": "cleared",
            "evidence": ["web/public/fonts-terminal/JetBrainsMono-OFL.txt"],
            "note": "",
            "used_by": [],
        }
    ]
    cases: list[tuple[str, bool]] = []

    cases.append(
        (
            "clean fixture is silent",
            not check_evidence(clean) and not check_ofl_text(clean),
        )
    )
    cases.append(
        (
            "R1 planted font is caught",
            bool(
                check_font_coverage(
                    [clean_font, "web/public/fonts/Stolen.woff2"], {"fonts": clean}
                )
            ),
        )
    )
    cases.append(
        (
            "R2 cleared-without-evidence is caught",
            bool(check_evidence([{**clean[0], "evidence": []}])),
        )
    )
    cases.append(
        (
            "R2 evidence pointing at nothing is caught",
            bool(check_evidence([{**clean[0], "evidence": ["nope/OFL.txt"]}])),
        )
    )
    cases.append(
        (
            "R3 OFL face without text is caught",
            bool(
                check_ofl_text(
                    [{**clean[0], "evidence": ["README.md"]}]
                )
            ),
        )
    )
    cases.append(
        (
            "R4 debt is reported",
            bool(
                check_debt(
                    [
                        {
                            **clean[0],
                            "status": "needs-license",
                            "license": "commercial",
                            "note": "buy it",
                        }
                    ]
                )
            ),
        )
    )
    cases.append(
        (
            "R5 planted copyleft dep is caught",
            bool(check_dep_names({"gsap-plugins-member", "react"})),
        )
    )
    cases.append(("R5 clean dep set is silent", not check_dep_names({"react", "gsap"})))
    cases.append(
        (
            "R7 builder without notices is caught",
            bool(check_packaging("extraResources: []")),
        )
    )
    cases.append(
        (
            "R7 builder with notices is silent",
            not check_packaging(
                "to: 'LICENSE'\nto: 'NOTICE'\nto: 'THIRD_PARTY_LICENSES.md'"
            ),
        )
    )

    failed = [name for name, ok in cases if not ok]
    for name, ok in cases:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    print(f"selftest: {len(cases) - len(failed)}/{len(cases)} passed")
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--strict",
        action="store_true",
        help="treat outstanding licence debt (needs-license / needs-evidence) as failure",
    )
    ap.add_argument(
        "--selftest", action="store_true", help="fault-inject the guard itself"
    )
    args = ap.parse_args()

    if args.selftest:
        return selftest()
    if not MANIFEST.is_file():
        print(
            f"frontend-licenses: {MANIFEST.relative_to(REPO)} is missing",
            file=sys.stderr,
        )
        return 1

    manifest = _load_manifest()
    violations, debt = run(manifest)
    for line in debt:
        print(f"  debt    {line}")
    for line in violations:
        print(f"  VIOLATION {line}")
    if violations:
        print(
            f"frontend-licenses: {len(violations)} violation(s); see FRONTEND_ASSET_LICENSES.md",
            file=sys.stderr,
        )
        return 1
    if debt and args.strict:
        print(
            f"frontend-licenses: {len(debt)} asset(s) without a licence — blocking under --strict",
            file=sys.stderr,
        )
        return 1
    print(
        f"frontend-licenses: ok ({len(manifest['fonts'])} fonts declared, "
        f"{len(debt)} outstanding licence item(s))"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
