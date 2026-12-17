import sys
from pathlib import Path

import pytest

from steb.capture.context import collect_context, guess_language, package_versions
from steb.capture.runner import CommandNotFoundError, run_and_capture
from steb.capture.service import capture_command
from steb.config import get_settings
from steb.ingest.parse import parse_error
from steb.store.sqlite import Store

FAIL = [sys.executable, "-c", "raise ValueError('boom 42')"]


def test_run_and_capture_exit_code_and_stderr() -> None:
    res = run_and_capture(FAIL, echo=False)
    assert res.exit_code == 1
    assert "ValueError: boom 42" in res.stderr
    ok = run_and_capture([sys.executable, "-c", "pass"], echo=False)
    assert ok.exit_code == 0 and ok.stderr == ""


def test_run_and_capture_keeps_tail_when_truncated() -> None:
    code = "import sys; sys.stderr.write('x' * 5000); raise SystemExit('THE END')"
    res = run_and_capture([sys.executable, "-c", code], echo=False, max_bytes=100)
    assert res.truncated
    assert res.stderr.endswith("THE END\n") or "THE END" in res.stderr
    assert len(res.stderr) <= 100


def test_command_not_found() -> None:
    with pytest.raises(CommandNotFoundError):
        run_and_capture(["definitely-not-a-command-xyz"], echo=False)
    with pytest.raises(ValueError):
        run_and_capture([], echo=False)


def test_guess_language() -> None:
    assert guess_language(["python3.12", "x.py"]) == "python"
    assert guess_language(["C:\\Python\\python.exe", "-m", "x"]) == "python"
    assert guess_language(["uv", "run", "pytest"]) == "python"
    assert guess_language(["npx", "jest"]) == "javascript"
    assert guess_language(["node", "index.js"]) == "javascript"
    assert guess_language(["cargo", "build"]) == "unknown"


def test_context_outside_git(tmp_path: Path) -> None:
    ctx = collect_context(["python", "x.py"], tmp_path)
    assert ctx.project == tmp_path.name
    assert ctx.git_commit is None and ctx.git_branch is None
    assert ctx.language == "python"
    assert ctx.os


def test_package_versions_from_dist_info(tmp_path: Path) -> None:
    site = tmp_path / "lib" / "site-packages"
    (site / "pandas" / "core").mkdir(parents=True)
    (site / "pandas-2.2.3.dist-info").mkdir()
    (site / "PyYAML-6.0.1.dist-info").mkdir()
    (site / "PyYAML-6.0.1.dist-info" / "top_level.txt").write_text("_yaml\nyaml\n")
    text = (
        "Traceback (most recent call last):\n"
        f'  File "{site / "pandas" / "core" / "frame.py"}", line 1, in f\n'
        f'  File "{site / "yaml" / "loader.py"}", line 1, in g\n'
        "ValueError: x\n"
    )
    assert package_versions(parse_error(text)) == {"pandas": "2.2.3", "yaml": "6.0.1"}


def test_capture_command_records_and_dedups(steb_home: Path) -> None:
    store = Store(get_settings().db_path)
    first = capture_command(FAIL, store, echo=False)
    assert first.exit_code == 1
    assert first.upsert is not None and first.upsert.created
    assert first.record is not None and first.record.exception_type == "ValueError"
    assert first.record.language == "python"
    second = capture_command(FAIL, store, echo=False)
    assert second.upsert is not None and not second.upsert.created
    assert second.record is not None and second.record.occurrence_count == 2
    ok = capture_command([sys.executable, "-c", "pass"], store, echo=False)
    assert ok.exit_code == 0 and ok.upsert is None
    store.close()
