"""HaSu home isolation: the HASU_HOME alias, the entry pin, and the unpinned-fallback warning.

HaSu is a distribution of Hasu agent; these tests pin the behaviour that keeps a HaSu
process off a same-host Hasu install's default ``~/.hermes`` home.
"""

from pathlib import Path

import pytest

import hermes_bootstrap
import hermes_constants

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def clean_home_env(monkeypatch):
    """No home pins, both fallback warnings unarmed, no context-local override."""
    for name in ("HERMES_HOME", "HASU_HOME", "HASU_QUIET_HOME_FALLBACK"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(hermes_constants, "_warned_default_home_fallback", False)
    monkeypatch.setattr(
        hermes_constants, "_profile_fallback_warned", True
    )  # keep the profile warning quiet
    monkeypatch.setattr(hermes_constants, "get_hermes_home_override", lambda: None)


def test_hasu_home_resolves_as_process_home(clean_home_env, monkeypatch, tmp_path):
    hasu = tmp_path / ".hasu"
    monkeypatch.setenv("HASU_HOME", str(hasu))
    assert hermes_constants.get_process_hermes_home() == hasu
    assert hermes_constants.get_hermes_home() == hasu


def test_hermes_home_wins_over_hasu_home(clean_home_env, monkeypatch, tmp_path):
    pinned = tmp_path / "pinned"
    monkeypatch.setenv("HERMES_HOME", str(pinned))
    monkeypatch.setenv("HASU_HOME", str(tmp_path / ".hasu"))
    assert hermes_constants.get_process_hermes_home() == pinned


def test_default_root_follows_hasu_home(clean_home_env, monkeypatch, tmp_path):
    hasu = tmp_path / ".hasu"
    monkeypatch.setenv("HASU_HOME", str(hasu))
    assert hermes_constants.get_default_hermes_root() == hasu


def test_unpinned_fallback_warns_once(clean_home_env, capsys):
    hermes_constants.get_hermes_home()
    assert "HASU_HOME" in capsys.readouterr().err
    hermes_constants.get_hermes_home()
    assert "HASU_HOME" not in capsys.readouterr().err  # one-shot latch


def test_quiet_flag_silences_fallback_warning(clean_home_env, monkeypatch, capsys):
    monkeypatch.setenv("HASU_QUIET_HOME_FALLBACK", "1")
    hermes_constants.get_hermes_home()
    assert "HASU_HOME" not in capsys.readouterr().err


def test_bootstrap_materializes_hasu_home(clean_home_env, monkeypatch, tmp_path):
    monkeypatch.setenv("HASU_HOME", str(tmp_path / "materialized"))
    hermes_bootstrap.materialize_hasu_home_env()
    import os

    assert os.environ["HERMES_HOME"] == str(tmp_path / "materialized")


def test_bootstrap_keeps_explicit_hermes_home(clean_home_env, monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "explicit"))
    monkeypatch.setenv("HASU_HOME", str(tmp_path / "materialized"))
    hermes_bootstrap.materialize_hasu_home_env()
    import os

    assert os.environ["HERMES_HOME"] == str(tmp_path / "explicit")


def test_entry_pins_default_only_when_unpinned(monkeypatch, tmp_path):
    from hermes_cli import hasu_entry

    env: dict[str, str] = {}
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert hasu_entry.pin_default_hasu_home(env) == str(tmp_path / ".hasu")
    assert env["HASU_HOME"] == str(tmp_path / ".hasu")

    assert hasu_entry.pin_default_hasu_home({"HERMES_HOME": "/somewhere"}) is None
    assert hasu_entry.pin_default_hasu_home({"HASU_HOME": "/already"}) is None


def test_hasu_script_entry_exists():
    """The console script declared in pyproject resolves to a real callable."""
    from hermes_cli import hasu_entry

    assert callable(hasu_entry.main)
    text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'hasu = "hermes_cli.hasu_entry:main"' in text


def test_root_hasu_entry_shim_still_works():
    """``python hasu_entry.py`` from a source checkout keeps working via the shim."""
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location(
        "_root_hasu_entry_shim", REPO_ROOT / "hasu_entry.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    assert callable(module.main)
    assert module.pin_default_hasu_home({"HERMES_HOME": "/somewhere"}) is None
