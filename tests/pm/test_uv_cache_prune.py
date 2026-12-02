"""Conservative cache pruning keeps every shipped lock's exact dependency pins."""
from pathlib import Path
import os

import pytest

from pm.uv_cache_prune import lock_package_names, prune_uv_cache_to_lock


def _lock(repo: Path, *pins: tuple[str, str]) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "uv.lock").write_text(
        "\n".join(f'[[package]]\nname = "{name}"\nversion = "{version}"\n' for name, version in pins),
        encoding="utf-8",
    )


def _archive(cache: Path, bucket: str, name: str, version: str) -> Path:
    root = cache / "archive-v0" / bucket
    info = root / f"{name}-{version}.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Name: {name}\nVersion: {version}\n", encoding="utf-8")
    (root / "module.py").write_text("VALUE = 'cached'\n", encoding="utf-8")
    return root


def test_prunes_an_obsolete_version_of_a_still_locked_distribution(tmp_path):
    repo, cache = tmp_path / "repo", tmp_path / "cache"
    _lock(repo, ("same-name", "2.0"))
    stale = _archive(cache, "old", "same_name", "1.0")
    current = _archive(cache, "current", "same_name", "2.0")

    assert prune_uv_cache_to_lock(cache, repo) == 1
    assert not stale.exists()
    assert (current / "module.py").is_file()


def test_counterexample_name_only_pruning_retains_the_obsolete_version(tmp_path):
    repo, cache = tmp_path / "repo", tmp_path / "cache"
    _lock(repo, ("same-name", "2.0"))
    stale = _archive(cache, "old", "same_name", "1.0")

    # The former policy retains every version as soon as its name is locked.
    assert "same-name" in lock_package_names(repo)
    assert stale.is_dir()


def test_keeps_the_independent_pm_locks_differing_pin(tmp_path):
    repo, cache = tmp_path / "repo", tmp_path / "cache"
    _lock(repo, ("shared", "2.0"))
    _lock(repo / "pm", ("shared", "1.0"), ("manager-only", "3.0"))
    app = _archive(cache, "app", "shared", "2.0")
    pm = _archive(cache, "pm", "shared", "1.0")
    pm_only = _archive(cache, "pm-only", "manager_only", "3.0")
    stale = _archive(cache, "stale", "shared", "0.9")

    prune_uv_cache_to_lock(cache, repo)

    assert app.is_dir()
    assert pm.is_dir()
    assert pm_only.is_dir()
    assert not stale.exists()
    # Existing callers keep the original core-lock name helper's contract.
    assert lock_package_names(repo) == {"shared"}


@pytest.mark.parametrize("project", ["pyproject.toml", "pm/pyproject.toml"])
def test_keeps_exact_build_system_requirements_outside_the_locks(tmp_path, project):
    repo, cache = tmp_path / "repo", tmp_path / "cache"
    _lock(repo, ("builder", "2.0"))
    config = repo / project
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        '[build-system]\nrequires = ["builder==1.0", "build-only==3.0"]\n', encoding="utf-8")
    locked = _archive(cache, "locked", "builder", "2.0")
    build = _archive(cache, "build", "builder", "1.0")
    build_only = _archive(cache, "build-only", "build_only", "3.0")
    stale = _archive(cache, "stale", "builder", "0.9")

    prune_uv_cache_to_lock(cache, repo)

    assert locked.is_dir()
    assert build.is_dir()
    assert build_only.is_dir()
    assert not stale.exists()


@pytest.mark.parametrize("dist,locked", [("ruamel.yaml", "ruamel-yaml"), ("Jaraco.Classes", "jaraco_classes")])
def test_normalizes_dotted_names_and_equivalent_versions(tmp_path, dist, locked):
    repo, cache = tmp_path / "repo", tmp_path / "cache"
    _lock(repo, (locked, "2.0"))
    current = _archive(cache, "current", dist, "2.0.0")
    stale = _archive(cache, "old", dist, "1.0")

    prune_uv_cache_to_lock(cache, repo)

    assert current.is_dir()
    assert not stale.exists()


@pytest.mark.parametrize("layout", ["no-marker", "invalid-version", "multiple-markers", "conflicting-metadata", "partial-metadata"])
def test_unknown_archive_metadata_is_preserved(tmp_path, layout):
    repo, cache = tmp_path / "repo", tmp_path / "cache"
    _lock(repo, ("known", "2.0"))
    version = "1.broken" if layout == "invalid-version" else "1.0"
    bucket = _archive(cache, "unknown", "unknown", version)
    info = bucket / f"unknown-{version}.dist-info"
    if layout == "no-marker":
        info.rename(bucket / "future-metadata-layout")
    elif layout == "multiple-markers":
        (bucket / "known-2.0.dist-info").mkdir()
    elif layout == "conflicting-metadata":
        (info / "METADATA").write_text("Name: known\nVersion: 2.0\n", encoding="utf-8")
    elif layout == "partial-metadata":
        (info / "METADATA").write_text("Name: unknown\n", encoding="utf-8")

    prune_uv_cache_to_lock(cache, repo)

    assert (bucket / "module.py").is_file()


@pytest.mark.platforms("posix")
@pytest.mark.parametrize("index", ["wheels-v7/pypi/pkg", "wheels-v7/url/hash/pkg", "sdists-v10/git/hash/revision"])
def test_pruning_invalidates_only_stale_wheel_pointers(tmp_path, index):
    repo, cache = tmp_path / "repo", tmp_path / "cache"
    _lock(repo, ("pkg", "2.0"))
    stale = _archive(cache, "old", "pkg", "1.0")
    current = _archive(cache, "current", "pkg", "2.0")
    pointers = cache / index
    pointers.mkdir(parents=True)
    old_link, current_link = pointers / "1.0-py3-none-any", pointers / "2.0-py3-none-any"
    old_link.symlink_to(os.path.relpath(stale, pointers), target_is_directory=True)
    current_link.symlink_to(os.path.relpath(current, pointers), target_is_directory=True)
    stale_http = old_link.with_name(old_link.name + ".http")
    current_http = current_link.with_name(current_link.name + ".http")
    stale_http.write_bytes(b"old HTTP cache pointer")
    current_http.write_bytes(b"current HTTP cache pointer")
    unknown = pointers / "future-format.msgpack"
    unknown.write_bytes(b"unknown layout stays conservative")

    prune_uv_cache_to_lock(cache, repo)

    assert not stale.exists()
    assert not old_link.is_symlink()
    assert not stale_http.exists()
    assert current_link.resolve() == current
    assert current_http.read_bytes() == b"current HTTP cache pointer"
    assert unknown.is_file()
    assert prune_uv_cache_to_lock(cache, repo) == 0


@pytest.mark.parametrize("requirement", ["builder>=1,<3", "builder==1.*", "builder @ https://example.invalid/builder.whl"])
def test_unresolved_build_requirements_keep_all_cached_versions(tmp_path, requirement):
    repo, cache = tmp_path / "repo", tmp_path / "cache"
    _lock(repo, ("builder", "2.0"))
    (repo / "pyproject.toml").write_text(
        f'[build-system]\nrequires = ["{requirement}"]\n', encoding="utf-8")
    candidate = _archive(cache, "candidate", "builder", "1.0")

    prune_uv_cache_to_lock(cache, repo)

    assert candidate.is_dir()


@pytest.mark.platforms("posix")
@pytest.mark.parametrize("linked", ["archive-v0", "wheels-v7", "wheels-v7/pypi", "sdists-v10"])
def test_pruning_never_follows_cache_directory_links_into_the_provider(tmp_path, linked):
    repo, cache, provider = tmp_path / "repo", tmp_path / "cache", tmp_path / "provider"
    _lock(repo, ("keep", "2.0"))
    _archive(provider, "old", "obsolete", "1.0")
    (provider / "pypi/obsolete").mkdir(parents=True)
    (provider / "pypi/obsolete/payload").write_bytes(b"provider bytes")
    (provider / "dangling").symlink_to("missing")
    before = {str(p.relative_to(provider)): os.readlink(p) if p.is_symlink() else p.read_bytes()
              for p in provider.rglob("*") if p.is_file() or p.is_symlink()}
    target = provider / "archive-v0" if linked == "archive-v0" else provider
    link = cache / linked
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target, target_is_directory=True)

    assert prune_uv_cache_to_lock(cache, repo) == 0

    after = {str(p.relative_to(provider)): os.readlink(p) if p.is_symlink() else p.read_bytes()
             for p in provider.rglob("*") if p.is_file() or p.is_symlink()}
    assert after == before


@pytest.mark.parametrize("index", ["sdists-v9/pypi/pkg/hash/revision", "sdists-v10/git/hash/revision/settings"])
def test_prunes_obsolete_built_wheels_without_dropping_required_wheels(tmp_path, index):
    from tests.pm._fixtures import _wheel

    repo, cache = tmp_path / "repo", tmp_path / "cache"
    _lock(repo, ("pkg", "2.0"))
    shard = cache / index
    shard.mkdir(parents=True)
    (shard / "metadata.msgpack").write_bytes(b"uv wheel metadata")
    stale = _wheel(shard, "pkg", "1.0")
    current = _wheel(shard, "pkg", "2.0")
    unknown = shard / "unknown-format.whl"
    unknown.write_bytes(b"unknown future wheel layout")
    data = shard / "src/pkg-1.0-py3-none-any.whl"
    data.parent.mkdir()
    data.write_bytes(stale.read_bytes())

    prune_uv_cache_to_lock(cache, repo)

    assert not stale.exists()
    assert current.is_file()
    assert unknown.is_file()
    assert data.is_file(), "a package-data wheel inside an sdist source is not a cache artifact"
