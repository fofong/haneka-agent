"""Deduplicate immutable output bytes without dropping any runtime path or feature.

Run after nested signing, on an output-owned bundle, never on a provider cache
or an installed/running app. DMG filesystems preserve the resulting hardlinks;
ZIP may expand them, so report each final artifact's measured size separately.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import stat
import uuid


import ctypes
from functools import lru_cache
import sys


@lru_cache(maxsize=1)
def _darwin_libc():
    library = ctypes.CDLL(None, use_errno=True)
    library.listxattr.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int]
    library.getxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p,
                               ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
    library.listxattr.restype = library.getxattr.restype = ctypes.c_ssize_t
    return library


def _xattrs(path: Path) -> tuple:
    if hasattr(os, "listxattr"):
        return tuple((key, getattr(os, "getxattr")(path, key, follow_symlinks=False))
                     for key in sorted(getattr(os, "listxattr")(path, follow_symlinks=False)))
    if sys.platform != "darwin":
        raise ValueError("extended-attribute inspection is unavailable on this platform")
    library = _darwin_libc()
    encoded = os.fsencode(path)
    size = library.listxattr(encoded, None, 0, 1)  # XATTR_NOFOLLOW
    if size < 0:
        raise OSError(ctypes.get_errno(), "listxattr failed", str(path))
    names = ctypes.create_string_buffer(size)
    if library.listxattr(encoded, names, size, 1) < 0:
        raise OSError(ctypes.get_errno(), "listxattr failed", str(path))
    result = []
    for name in sorted(filter(None, names.raw.split(b"\0"))):
        length = library.getxattr(encoded, name, None, 0, 0, 1)
        if length < 0:
            raise OSError(ctypes.get_errno(), "getxattr failed", str(path))
        value = ctypes.create_string_buffer(length)
        if library.getxattr(encoded, name, value, length, 0, 1) < 0:
            raise OSError(ctypes.get_errno(), "getxattr failed", str(path))
        result.append((name, value.raw))
    return tuple(result)


def _metadata(path: Path) -> tuple:
    info = path.stat(follow_symlinks=False)
    return (info.st_size, info.st_mode, info.st_uid, info.st_gid,
            info.st_mtime_ns, getattr(info, "st_flags", 0), _xattrs(path))


def _digest(path: Path) -> bytes:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.digest()


def _link_duplicate(original: Path, duplicate: Path) -> None:
    # A sibling temporary link makes replacement atomic; no unlink-first gap.
    temporary = duplicate.with_name(f".{duplicate.name}.dedup-{uuid.uuid4().hex}")
    try:
        os.link(original, temporary, follow_symlinks=False)
        os.replace(temporary, duplicate)
    finally:
        temporary.unlink(missing_ok=True)


def _dedup_metadata(path: Path, root: Path) -> tuple:
    metadata = _metadata(path)
    relative = path.relative_to(root).parts
    if relative[:4] == ("Contents", "Resources", "agent-payload", "tools"):
        # Pinned tool trees are content-addressed, immutable outputs. Copy times
        # are not part of their facts digest; all other metadata is retained.
        return (*metadata[:4], 0, *metadata[5:])
    return metadata


def deduplicate_bundle(app: Path) -> dict[str, int]:
    """Keep all paths, contents, permissions and xattrs; pin tool copy times."""
    app = Path(app)
    if app.is_symlink():
        raise ValueError("refusing a symlink bundle root")
    app = app.resolve(strict=True)
    if app.suffix != ".app" or not (app / "Contents/Resources").is_dir():
        raise ValueError("expected an assembled .app with Contents/Resources")
    candidates: dict[tuple, list[Path]] = defaultdict(list)
    inodes = Counter()
    for directory, dirs, files in os.walk(app, followlinks=False):
        dirs[:] = sorted(name for name in dirs if name != "_CodeSignature")
        for name in sorted(files):
            path = Path(directory) / name
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or not info.st_size or getattr(info, "st_flags", 0):
                continue
            inodes[(info.st_dev, info.st_ino)] += 1
            candidates[_dedup_metadata(path, app)].append(path)
    linked = saved = 0
    for metadata, paths in candidates.items():
        if len(paths) < 2:
            continue
        originals: dict[bytes, Path] = {}
        for path in paths:
            info = path.stat()
            if info.st_nlink > inodes[(info.st_dev, info.st_ino)]:
                continue  # An existing link outside this output must remain independent.
            digest = _digest(path)
            original = originals.setdefault(digest, path)
            if original == path or original.stat().st_ino == path.stat().st_ino:
                continue
            # A concurrent writer must not turn content preservation into data loss.
            if _dedup_metadata(path, app) != metadata or _dedup_metadata(original, app) != metadata:
                raise RuntimeError("bundle changed during deduplication")
            _link_duplicate(original, path)
            linked += 1
            saved += metadata[0]
    return {"linked_files": linked, "unique_bytes_avoided": saved}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    print(json.dumps(deduplicate_bundle(parser.parse_args().app), sort_keys=True))
