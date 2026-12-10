"""Shared fixtures: every test runs against throwaway folders, never real data."""
import importlib
import sys

import pytest


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path, monkeypatch):
    home = tmp_path / "companion_home"
    profile = tmp_path / "hermes_profile"
    home.mkdir()
    profile.mkdir()
    monkeypatch.setenv("COMPANION_HOME", str(home))
    monkeypatch.setenv("HERMES_PROFILE_DIR", str(profile))
    monkeypatch.setenv("COMPANION_ENV", "dev")
    monkeypatch.setenv("COMPANION_DRY_SEND", "1")
    monkeypatch.setenv("COMPANION_NO_PRESENCE", "1")
    cfg = sys.modules.get("companion_core.config")
    if cfg is not None:
        importlib.reload(cfg)
    yield
    monkeypatch.undo()
    cfg = sys.modules.get("companion_core.config")
    if cfg is not None:
        importlib.reload(cfg)
