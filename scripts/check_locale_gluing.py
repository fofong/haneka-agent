#!/usr/bin/env python3
"""Locale glue checker (batch D, 2026-11-17).

The Haneka display rebrand substituted the brand token directly into localized
strings. In agglutinative languages (hu, tr, fi, uk, ...) the translator had
glued a case suffix onto the brand with a lowercase boundary — e.g. Hungarian
`Hasunek` / `Hasuszel` / `Hasuben` / `Hasube` — which is broken: the brand
token must stay intact and the suffix attaches with correct vowel harmony
(`Hasunak` / `Hasuval` / `Hasuban` / `Hasuba`).

This script enumerates every occurrence of `Haneka` immediately followed by a
lowercase ASCII letter across `locales/*.yaml` and prints a file:line list.

Known-good patterns (not flagged):
  * `Hasut` — Hungarian accusative, reviewed and legal.
  * `Haneka-t` / hyphenated forms — the hyphen keeps the brand intact.

Exit codes:
  0  no suspected glue instances
  1  suspected glue instances found (list printed)
  2  usage error

Usage:
  python3 scripts/check_locale_gluing.py [locales_dir]
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# `Haneka` followed by a lowercase ASCII letter = suspected glued suffix.
GLUE_RE = re.compile(r"Haneka[a-z]+")

# Reviewed, legal forms: `Hasut` (accusative) plus the corrected Hungarian
# case forms shipped in batch D. Extend only after a native-speaker review.
LEGAL = re.compile(r"^Hasut$|^Haneka(nak|val|ban|ba)$")

# Languages whose grammar actively glues case suffixes onto nouns — hits in
# these files are highlighted as priority review targets.
AGGLUTINATIVE_HINTS = {
    "hu",
    "tr",
    "fi",
    "uk",
    "cs",
    "pl",
    "sk",
    "kk",
    "uz",
    "az",
    "hy",
    "ka",
}


def main(argv: list[str]) -> int:
    locales_dir = (
        Path(argv[1])
        if len(argv) > 1
        else Path(__file__).resolve().parent.parent / "locales"
    )
    if not locales_dir.is_dir():
        print(f"error: not a directory: {locales_dir}", file=sys.stderr)
        return 2

    findings: list[tuple[str, int, str, str]] = []  # (file, line, token, context)
    for path in sorted(locales_dir.glob("*.yaml")):
        lang = path.name.split(".")[0]
        priority = lang in AGGLUTINATIVE_HINTS
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for token in GLUE_RE.findall(line):
                if LEGAL.match(token):
                    continue
                findings.append(
                    (
                        f"{path.name}{' *' if priority else ''}",
                        lineno,
                        token,
                        line.strip(),
                    )
                )

    if not findings:
        print(f"OK: no 'Haneka'+lowercase glue found under {locales_dir}")
        return 0

    print(
        f"{len(findings)} suspected glue instance(s) ('*' = agglutinative-language file, review first):"
    )
    for fname, lineno, token, ctx in findings:
        print(f"  {fname}:{lineno}: [{token}] {ctx[:120]}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
