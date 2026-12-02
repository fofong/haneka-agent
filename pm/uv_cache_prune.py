"""Exact-to-lock pruning for uv caches.

The lock is the contract for anything downstream consumes wholesale: a
shipped bundle payload and a rolling CI cache snapshot both must not carry
wheels the project's uv.lock cannot resolve. Rolling caches accumulate
entries for superseded pins (prefix restores across dependency changes);
pruning to the lock keeps every consumer exact without discarding wheels
the current lock still needs (unlike ``uv cache prune --ci``).
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path


def _normalized(name: str) -> str:
    """PEP 503 name: a ``ruamel.yaml-*.dist-info`` bucket is the lock's ``ruamel-yaml``."""
    return re.sub(r"[-_.]+", "-", name).lower()


def lock_package_names(source_repo: Path) -> set[str]:
    """Dist names the lock can resolve; the exactness contract for a cache."""
    import tomllib

    data = tomllib.loads((source_repo / "uv.lock").read_text(encoding="utf-8"))
    return {_normalized(entry["name"]) for entry in data["package"]}


def _cache_directory(path: Path, cache: Path) -> bool:
    """Never follow a staged directory link back into a provider's cache."""
    parts = path.relative_to(cache).parts
    return path.is_dir() and all(
        not cache.joinpath(*parts[:index]).is_symlink() for index in range(len(parts) + 1))


def _drop_dangling_links(cache: Path) -> int:
    """Delete wheel and sdist links whose ``archive-v0/`` bucket is gone.

    URL, git and named-index entries sit a hash directory deeper than ``pypi``
    and are not pruned by name, but their links point into buckets the prune
    removed. A link with no target is never a cache hit, and a payload that
    ships one fails ``publish_prepared``'s link check. ``os.walk`` lists a
    dangling link among the files, so the walk never follows one.
    """
    dropped = 0
    for family_dir in (*cache.glob("wheels-v*"), *cache.glob("sdists-v*")):
        if not _cache_directory(family_dir, cache):
            continue
        for directory, _dirs, files in os.walk(family_dir):
            for name in files:
                entry = Path(directory, name)
                if entry.is_symlink() and not entry.exists():
                    entry.unlink()
                    dropped += 1
                    http = entry.with_name(entry.name + ".http")
                    if http.is_file() or http.is_symlink():
                        http.unlink()
                        dropped += 1
    return dropped


def prune_uv_cache_to_lock(cache: Path, source_repo: Path) -> int:
    """Delete cache entries for dists the lock cannot resolve.

    Unidentifiable buckets (no dist-info) survive — pruning fails open for
    unknown layouts, never for identifiable stale pins. Links left without a
    target go too. Returns the pruned entry count for the build log.
    """
    import tomllib

    from email.parser import Parser

    from packaging.version import InvalidVersion, Version

    keep: dict[str, set[Version | str]] = {}
    locks = [source_repo / "uv.lock", source_repo / "pm/uv.lock"]
    for lock in locks:
        if not lock.is_file() and lock != locks[0]:
            continue
        data = tomllib.loads(lock.read_text(encoding="utf-8"))
        for entry in data["package"]:
            keep.setdefault(_normalized(entry["name"]), set()).add(Version(entry["version"]))
    from packaging.requirements import Requirement

    for config in (source_repo / "pyproject.toml", source_repo / "pm/pyproject.toml"):
        if not config.is_file():
            continue
        project = tomllib.loads(config.read_text(encoding="utf-8"))
        for raw in project.get("build-system", {}).get("requires", []):
            requirement = Requirement(raw)
            versions = keep.setdefault(_normalized(requirement.name), set())
            specs = list(requirement.specifier)
            if len(specs) == 1 and specs[0].operator in {"==", "==="} and "*" not in specs[0].version:
                versions.add(Version(specs[0].version))
            else:
                # An unresolved build requirement cannot justify removing any version.
                versions.add("*")
    dist_info = re.compile(r"([A-Za-z0-9_.]+?)-(\d[^-]*)\.dist-info")

    def stale_bucket(bucket: Path) -> bool:
        markers = list(bucket.glob("*.dist-info"))
        if len(markers) != 1:
            return False
        match = dist_info.fullmatch(markers[0].name)
        if match is None:
            return False
        name = _normalized(match.group(1))
        metadata = markers[0] / "METADATA"
        try:
            version = Version(match.group(2))
            if metadata.exists() or metadata.is_symlink():
                headers = Parser().parsestr(metadata.read_text(encoding="utf-8"), headersonly=True)
                if (len(headers.get_all("Name", [])) != 1 or len(headers.get_all("Version", [])) != 1
                        or _normalized(headers["Name"]) != name or Version(headers["Version"]) != version):
                    return False
        except (OSError, UnicodeError, InvalidVersion):
            return False
        versions = keep.get(name, set())
        return "*" not in versions and version not in versions

    pruned = 0
    archive = cache / "archive-v0"
    if _cache_directory(archive, cache):
        for bucket in archive.iterdir():
            if not _cache_directory(bucket, cache):
                continue
            if stale_bucket(bucket):
                shutil.rmtree(bucket, ignore_errors=True)
                pruned += 1
    for family_dir in (*cache.glob("wheels-v*/pypi"), *cache.glob("sdists-v*/pypi")):
        if not _cache_directory(family_dir, cache):
            continue
        for entry in family_dir.iterdir():
            if _cache_directory(entry, cache) and _normalized(entry.name) not in keep:
                shutil.rmtree(entry, ignore_errors=True)
                pruned += 1
    return pruned + _drop_dangling_links(cache)
