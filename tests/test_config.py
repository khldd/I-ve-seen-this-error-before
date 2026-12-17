from pathlib import Path

import pytest

from steb.config import get_settings, reset_settings


def test_env_overrides_home(steb_home: Path) -> None:
    s = get_settings()
    assert s.steb_home == steb_home
    assert s.db_path == steb_home / "steb.db"


def test_empty_env_keeps_default(monkeypatch: pytest.MonkeyPatch, steb_home: Path) -> None:
    monkeypatch.setenv("EMBEDDING_MODEL", "")
    reset_settings()
    assert get_settings().embedding_model.endswith("all-MiniLM-L6-v2")


def test_settings_cached(steb_home: Path) -> None:
    assert get_settings() is get_settings()
