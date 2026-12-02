"""Content-preserving deduplication of an assembled local macOS bundle."""
from __future__ import annotations

import os
from pathlib import Path
import sys

import pytest


def _bundle(tmp_path):
    root = tmp_path / "Haneka Agent.app"
    (root / "Contents/Resources/one").mkdir(parents=True)
    (root / "Contents/Resources/two").mkdir()
    return root


def _twins(root, first_mode=0o644, second_mode=0o644):
    first = root / "Contents/Resources/one/data.bin"
    second = root / "Contents/Resources/two/data.bin"
    for path, mode in ((first, first_mode), (second, second_mode)):
        path.write_bytes(b"retained runtime bytes\n" * 100)
        path.chmod(mode)
        os.utime(path, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    return first, second


def test_counterexample_copying_twins_without_dedup_keeps_wasted_inodes(tmp_path):
    root = _bundle(tmp_path)
    first, second = _twins(root)
    assert first.read_bytes() == second.read_bytes()
    assert first.stat().st_ino != second.stat().st_ino


def test_dedup_preserves_every_path_byte_mode_and_mtime(tmp_path):
    from scripts.bundles.compact_haneka_macos import deduplicate_bundle

    root = _bundle(tmp_path)
    first, second = _twins(root)
    before = {p.relative_to(root): (p.read_bytes(), p.stat().st_mode, p.stat().st_mtime_ns) for p in (first, second)}
    result = deduplicate_bundle(root)
    assert first.stat().st_ino == second.stat().st_ino
    assert result["linked_files"] == 1
    assert result["unique_bytes_avoided"] == first.stat().st_size
    assert {p.relative_to(root): (p.read_bytes(), p.stat().st_mode, p.stat().st_mtime_ns) for p in (first, second)} == before
    assert deduplicate_bundle(root)["linked_files"] == 0


def test_sealer_deduplicates_only_after_signing_and_preserves_tool_hash_step(tmp_path, monkeypatch):
    from scripts.bundles import seal_haneka_macos

    root = _bundle(tmp_path)
    first, second = _twins(root)
    calls = []
    monkeypatch.setattr(seal_haneka_macos.subprocess, "run", lambda argv, **kwargs: calls.append(argv))
    monkeypatch.setattr(seal_haneka_macos, "rehash_tools", lambda path: calls.append(["rehash", str(path)]))
    seal_haneka_macos.seal(root)
    assert first.stat().st_ino == second.stat().st_ino
    assert calls[1][0] == "rehash"
    assert calls[-1][:4] == ["codesign", "--verify", "--deep", "--strict"]


def test_dedup_does_not_merge_different_permissions_or_timestamps(tmp_path):
    from scripts.bundles.compact_haneka_macos import deduplicate_bundle

    root = _bundle(tmp_path)
    first, second = _twins(root, second_mode=0o755)
    assert deduplicate_bundle(root)["linked_files"] == 0
    second.chmod(0o644)
    os.utime(second, ns=(1_700_000_001_000_000_000, 1_700_000_001_000_000_000))
    assert deduplicate_bundle(root)["linked_files"] == 0
    assert first.stat().st_ino != second.stat().st_ino


def test_dedup_allows_copy_timestamps_to_differ_for_immutable_tool_bytes(tmp_path):
    from scripts.bundles.compact_haneka_macos import deduplicate_bundle

    root = _bundle(tmp_path)
    first = root / "Contents/Resources/agent-payload/tools/tool-one/include/header.h"
    second = root / "Contents/Resources/agent-payload/tools/tool-two/include/header.h"
    for index, path in enumerate((first, second)):
        path.parent.mkdir(parents=True)
        path.write_bytes(b"same pinned header bytes\n")
        os.utime(path, ns=(1_700_000_000_000_000_000 + index, 1_700_000_000_000_000_000 + index))
    assert deduplicate_bundle(root)["linked_files"] == 1
    assert first.read_bytes() == second.read_bytes()
    assert first.stat().st_ino == second.stat().st_ino


def test_dedup_never_follows_symlinks_or_links_to_source_outside_bundle(tmp_path):
    from scripts.bundles.compact_haneka_macos import deduplicate_bundle

    root = _bundle(tmp_path)
    first, second = _twins(root)
    outside = tmp_path / "source.bin"
    outside.write_bytes(first.read_bytes())
    original_inode = outside.stat().st_ino
    (root / "Contents/Resources/external-link").symlink_to(outside)
    (root / "Contents/Resources/external-dir").symlink_to(tmp_path, target_is_directory=True)
    deduplicate_bundle(root)
    assert first.stat().st_ino == second.stat().st_ino
    assert outside.stat().st_ino == original_inode
    assert outside.stat().st_ino != first.stat().st_ino
    assert (root / "Contents/Resources/external-link").is_symlink()
    alias = tmp_path / "Alias.app"
    alias.symlink_to(root, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        deduplicate_bundle(alias)


def test_dedup_rejects_sharing_an_existing_external_inode(tmp_path):
    from scripts.bundles.compact_haneka_macos import deduplicate_bundle

    root = _bundle(tmp_path)
    first, second = _twins(root)
    outside = tmp_path / "provider-cache.bin"
    outside.hardlink_to(first)
    assert deduplicate_bundle(root)["linked_files"] == 0
    assert first.stat().st_ino != second.stat().st_ino


def test_dedup_skips_signature_envelopes_and_distinct_content(tmp_path):
    from scripts.bundles.compact_haneka_macos import deduplicate_bundle

    root = _bundle(tmp_path)
    first, second = _twins(root)
    second.write_bytes(b"different runtime bytes\n")
    signature = root / "Contents/_CodeSignature"
    signature.mkdir()
    seal = signature / "CodeResources"
    seal.write_bytes(first.read_bytes())
    seal.chmod(0o644)
    os.utime(seal, ns=(first.stat().st_atime_ns, first.stat().st_mtime_ns))
    assert deduplicate_bundle(root)["linked_files"] == 0
    assert first.stat().st_ino != seal.stat().st_ino


@pytest.mark.platforms("macos", "linux")
def test_dedup_keeps_different_extended_attributes_separate(tmp_path):
    from scripts.bundles.compact_haneka_macos import deduplicate_bundle

    root = _bundle(tmp_path)
    first, second = _twins(root)
    key = "dev.hongyun.haneka.test" if sys.platform == "darwin" else "user.haneka.test"
    if sys.platform == "darwin":
        import subprocess
        subprocess.run(["/usr/bin/xattr", "-wx", key, b"separate metadata".hex(), str(second)], check=True)
    else:
        try:
            getattr(os, "setxattr")(second, key, b"separate metadata")
        except OSError:
            pytest.skip("test filesystem does not support extended attributes")
    assert deduplicate_bundle(root)["linked_files"] == 0
    assert first.stat().st_ino != second.stat().st_ino
