#!/usr/bin/env python3
"""Rebrand every committed icon output from ONE master artwork PNG.

Why this script exists
----------------------
The 2026-11-17 rebrand (eb09a0217e) replaced 75 committed icon files by hand
and left no generator behind, so the next mark swap had nothing to re-run.
This script makes the swap deterministic and revertable: one master in,
every downstream surface out, no interactive step.

Usage (from repo root)
----------------------
    python3 scripts/rebrand-icons.py --master ~/Downloads/hanekaicon.png
    python3 scripts/rebrand-icons.py --master ... --dry-run     # plan only
    python3 scripts/rebrand-icons.py --master ... --only desktop,web

What the master must look like
------------------------------
A full-bleed squircle artwork on a solid near-black background (the shape a
image generator emits: rounded-square art, black corners, no alpha). The
black is turned into transparency by a border-connected flood fill, so dark
pixels *inside* the artwork survive; the alpha edge is feathered by 1px to
kill the antialiasing fringe.

Geometry follows the incumbent committed art (measured 2026-11-18):
  - square targets are full-bleed (opaque bbox ~= the whole canvas),
  - Wide310x150 tiles centre the mark at 2/3 of the tile height,
  - .icns carries the full 16..1024 iconset, .ico 16..256.

Outputs are the same 75 paths as eb09a0217e plus nothing else, so
`git diff --stat` after a run is the review surface.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

REPO = Path(__file__).resolve().parent.parent
BLACK_MAX = 90  # a pixel this dark counts as background
FEATHER_PX = 0.7  # gaussian radius applied to the alpha channel only
RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS  # type: ignore[attr-defined]

ICO_SIZES = [16, 24, 32, 48, 64, 128, 256]
FAVICON_SIZES = [16, 24, 32, 48]
ICNS_SIZES = [16, 32, 64, 128, 256, 512, 1024]

# Windows tile geometry (name -> (w, h)); square tiles have w == h.
APPX_BASE = "apps/desktop/assets/appx"
APPX_TARGETS: dict[str, tuple[int, int]] = {}
for family, base in (
    ("Square150x150Logo", 150),
    ("Square44x44Logo", 44),
    ("StoreLogo", 50),
):
    APPX_TARGETS[f"{family}.png"] = (base, base)
    for scale, mult in (("125", 1.25), ("150", 1.5), ("200", 2.0), ("400", 4.0)):
        APPX_TARGETS[f"{family}.scale-{scale}.png"] = (
            round(base * mult),
            round(base * mult),
        )
for n in (16, 20, 24, 30, 32, 36, 40, 48, 60, 64, 72, 80, 96, 256):
    for suffix in ("", "_altform-lightunplated", "_altform-unplated"):
        APPX_TARGETS[f"Square44x44Logo.targetsize-{n}{suffix}.png"] = (n, n)
for scale, mult in (("125", 1.25), ("150", 1.5), ("200", 2.0), ("400", 4.0)):
    APPX_TARGETS[f"Wide310x150Logo.scale-{scale}.png"] = (
        round(310 * mult),
        round(150 * mult),
    )
APPX_TARGETS["Wide310x150Logo.png"] = (310, 150)

TAURI = "apps/bootstrap-installer/src-tauri/icons"


def cutout(path: Path) -> Image.Image:
    """Master PNG -> RGBA with the border-connected black background removed."""
    src = Image.open(path).convert("RGB")
    arr = np.asarray(src).astype(np.int16)
    dark = arr.max(axis=2) <= BLACK_MAX

    # Border-connected flood fill (BFS over the dark mask). Dark pixels that
    # are enclosed by the artwork are never reached and stay opaque.
    h, w = dark.shape
    keep = np.zeros(dark.shape, dtype=bool)
    seen = np.zeros(dark.shape, dtype=bool)
    q: deque[tuple[int, int]] = deque()
    for x in range(w):
        for y in (0, h - 1):
            if dark[y, x] and not seen[y, x]:
                seen[y, x] = True
                q.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if dark[y, x] and not seen[y, x]:
                seen[y, x] = True
                q.append((y, x))
    while q:
        y, x = q.popleft()
        keep[y, x] = True
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ny, nx = y + dy, x + dx
            if 0 <= ny < h and 0 <= nx < w and dark[ny, nx] and not seen[ny, nx]:
                seen[ny, nx] = True
                q.append((ny, nx))

    alpha = np.where(keep, 0, 255).astype(np.uint8)
    img = Image.fromarray(np.dstack([np.asarray(src), alpha]), "RGBA")
    if FEATHER_PX > 0:
        a = img.getchannel("A").filter(ImageFilter.GaussianBlur(FEATHER_PX))
        img.putalpha(a)
    return img


def fit(img: Image.Image, w: int, h: int, *, wide: bool = False) -> Image.Image:
    """Place the mark on a w x h transparent canvas (full-bleed, or centred for wide tiles)."""
    if not wide:
        return img.resize((w, h), RESAMPLE)
    side = round(h * 2 / 3)
    art = img.resize((side, side), RESAMPLE)
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    canvas.paste(art, ((w - side) // 2, (h - side) // 2), art)
    return canvas


def mono(img: Image.Image) -> Image.Image:
    gray = img.convert("L")
    out = Image.merge("RGBA", [gray, gray, gray, img.getchannel("A")])
    return out


def write_icns(master: Image.Image, dest: Path, dry: bool) -> None:
    with tempfile.TemporaryDirectory() as td:
        set_dir = Path(td) / "icon.iconset"
        set_dir.mkdir()
        for px in ICNS_SIZES:
            tile = fit(master, px, px)
            if px <= 512:
                tile.save(set_dir / f"icon_{px}x{px}.png")
            if px * 2 <= 1024:
                tile.resize((px * 2, px * 2), RESAMPLE).save(
                    set_dir / f"icon_{px}x{px}@2x.png"
                )
        if dry:
            return
        dest.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["iconutil", "-c", "icns", str(set_dir), "-o", str(dest)], check=True
        )


def write_ico(master: Image.Image, dest: Path, sizes: list[int], dry: bool) -> None:
    if dry:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    frames = [fit(master, s, s) for s in sizes]
    frames[0].save(
        dest, format="ICO", sizes=[(s, s) for s in sizes], append_images=frames[1:]
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--master", required=True, type=Path, help="full-bleed squircle art on black"
    )
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument(
        "--only", default="desktop,appx,tauri,web,dmg", help="comma list of groups"
    )
    args = ap.parse_args()

    groups = {g.strip() for g in args.only.split(",")}
    master = fit(cutout(args.master), 1024, 1024)
    mark_mono = mono(master)
    plan: list[str] = []

    def png(rel: str, img: Image.Image) -> None:
        dest = REPO / rel
        plan.append(rel)
        if not args.dry_run:
            dest.parent.mkdir(parents=True, exist_ok=True)
            img.save(dest)

    if "desktop" in groups:
        for rel in ("icon.png", "icon-mac.png", "icon-dark.png"):
            png(f"apps/desktop/assets/{rel}", master)
        for rel in ("art-light.png", "art-dark.png"):
            png(f"apps/desktop/assets/icon.icon/Assets/{rel}", master)
        png("apps/desktop/assets/icon.icon/Assets/mono.png", mark_mono)
        for rel in ("icon.icns", "icon-dark.icns"):
            plan.append(f"apps/desktop/assets/{rel}")
            write_icns(master, REPO / f"apps/desktop/assets/{rel}", args.dry_run)
        for rel in ("icon.ico", "icon-dark.ico"):
            plan.append(f"apps/desktop/assets/{rel}")
            write_ico(
                master, REPO / f"apps/desktop/assets/{rel}", ICO_SIZES, args.dry_run
            )

    if "appx" in groups:
        for name, (w, h) in sorted(APPX_TARGETS.items()):
            png(f"{APPX_BASE}/{name}", fit(master, w, h, wide=w != h))

    if "tauri" in groups:
        png("apps/bootstrap-installer/public/hasu-mark.png", fit(master, 256, 256))
        png(f"{TAURI}/128x128.png", fit(master, 128, 128))
        png(f"{TAURI}/128x128@2x.png", fit(master, 256, 256))
        png(f"{TAURI}/32x32.png", fit(master, 32, 32))
        for rel in ("art-light.png", "art-dark.png"):
            png(f"{TAURI}/icon.icon/Assets/{rel}", master)
        png(f"{TAURI}/icon.icon/Assets/mono.png", mark_mono)
        plan.append(f"{TAURI}/icon.icns")
        write_icns(master, REPO / f"{TAURI}/icon.icns", args.dry_run)
        plan.append(f"{TAURI}/icon.ico")
        write_ico(master, REPO / f"{TAURI}/icon.ico", ICO_SIZES, args.dry_run)

    if "web" in groups:
        for rel in ("web/public/favicon.ico", "website/static/img/favicon.ico"):
            plan.append(rel)
            write_ico(master, REPO / rel, FAVICON_SIZES, args.dry_run)

    if "dmg" in groups:
        plan.append("apps/desktop/packaging/dmg-volume.icns")
        write_icns(
            master, REPO / "apps/desktop/packaging/dmg-volume.icns", args.dry_run
        )

    print(f"{'[dry-run] ' if args.dry_run else ''}{len(plan)} 个产物")
    for rel in plan:
        print("  " + rel)
    return 0


if __name__ == "__main__":
    sys.exit(main())
