"""Haneka home isolation: the HANEKA_HOME alias, the entry pin, and the unpinned-fallback warning.

Haneka Agent is a distribution of Hermes Agent; these tests pin the behaviour that keeps a
Haneka process off a same-host Hermes install's default ``~/.hermes`` home.
"""

from pathlib import Path

import pytest

import hermes_bootstrap
import hermes_constants

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def clean_home_env(monkeypatch):
    """No home pins, both fallback warnings unarmed, no context-local override."""
    for name in ("HERMES_HOME", "HANEKA_HOME", "HASU_HOME", "HETU_HOME",
                 "HANEKA_QUIET_HOME_FALLBACK", "HASU_QUIET_HOME_FALLBACK"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(hermes_constants, "_warned_default_home_fallback", False)
    monkeypatch.setattr(
        hermes_constants, "_profile_fallback_warned", True
    )  # keep the profile warning quiet
    monkeypatch.setattr(hermes_constants, "get_hermes_home_override", lambda: None)


def test_haneka_home_resolves_as_process_home(clean_home_env, monkeypatch, tmp_path):
    hasu = tmp_path / ".hasu"
    monkeypatch.setenv("HANEKA_HOME", str(hasu))
    assert hermes_constants.get_process_hermes_home() == hasu
    assert hermes_constants.get_hermes_home() == hasu


def test_hermes_home_wins_over_haneka_home(clean_home_env, monkeypatch, tmp_path):
    pinned = tmp_path / "pinned"
    monkeypatch.setenv("HERMES_HOME", str(pinned))
    monkeypatch.setenv("HANEKA_HOME", str(tmp_path / ".hasu"))
    assert hermes_constants.get_process_hermes_home() == pinned


def test_default_root_follows_haneka_home(clean_home_env, monkeypatch, tmp_path):
    hasu = tmp_path / ".hasu"
    monkeypatch.setenv("HANEKA_HOME", str(hasu))
    assert hermes_constants.get_default_hermes_root() == hasu


def test_unpinned_fallback_warns_once(clean_home_env, capsys):
    hermes_constants.get_hermes_home()
    assert "HANEKA_HOME" in capsys.readouterr().err
    hermes_constants.get_hermes_home()
    assert "HANEKA_HOME" not in capsys.readouterr().err  # one-shot latch


def test_quiet_flag_silences_fallback_warning(clean_home_env, monkeypatch, capsys):
    monkeypatch.setenv("HANEKA_QUIET_HOME_FALLBACK", "1")
    hermes_constants.get_hermes_home()
    assert "HANEKA_HOME" not in capsys.readouterr().err


def test_bootstrap_materializes_haneka_home(clean_home_env, monkeypatch, tmp_path):
    monkeypatch.setenv("HANEKA_HOME", str(tmp_path / "materialized"))
    hermes_bootstrap.materialize_haneka_home_env()
    import os

    assert os.environ["HERMES_HOME"] == str(tmp_path / "materialized")


def test_bootstrap_keeps_explicit_hermes_home(clean_home_env, monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "explicit"))
    monkeypatch.setenv("HANEKA_HOME", str(tmp_path / "materialized"))
    hermes_bootstrap.materialize_haneka_home_env()
    import os

    assert os.environ["HERMES_HOME"] == str(tmp_path / "explicit")


def test_entry_pins_default_only_when_unpinned(monkeypatch, tmp_path):
    from hermes_cli import haneka_entry

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert haneka_entry.pin_default_haneka_home({}) == str(tmp_path / ".haneka")
    env: dict[str, str] = {}
    assert haneka_entry.pin_default_haneka_home(env) == str(tmp_path / ".haneka")
    assert env["HANEKA_HOME"] == str(tmp_path / ".haneka")

    assert haneka_entry.pin_default_haneka_home({"HERMES_HOME": "/somewhere"}) is None
    assert haneka_entry.pin_default_haneka_home({"HANEKA_HOME": "/already"}) is None


def test_entry_falls_back_to_retired_home_when_present(monkeypatch, tmp_path):
    """An existing ~/.hasu install keeps its data: the retired home is pinned instead."""
    from hermes_cli import haneka_entry

    (tmp_path / ".hasu").mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert haneka_entry.pin_default_haneka_home({}) == str(tmp_path / ".hasu")


def test_haneka_script_entry_exists():
    """The console script declared in pyproject resolves to a real callable."""
    from hermes_cli import haneka_entry

    assert callable(haneka_entry.main)
    text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'haneka = "hermes_cli.haneka_entry:main"' in text


def test_root_haneka_entry_shim_still_works():
    """``python haneka_entry.py`` from a source checkout keeps working via the shim."""
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location(
        "_root_haneka_entry_shim", REPO_ROOT / "haneka_entry.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    assert callable(module.main)
    assert module.pin_default_haneka_home({"HERMES_HOME": "/somewhere"}) is None
