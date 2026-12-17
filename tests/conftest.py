from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from steb.config import reset_settings

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def steb_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Point steb at an empty temporary home directory."""
    home = tmp_path / "steb_home"
    monkeypatch.setenv("STEB_HOME", str(home))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    reset_settings()
    yield home
    reset_settings()
