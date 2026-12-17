import sys
from pathlib import Path

from typer.testing import CliRunner

from steb.cli import app

runner = CliRunner()


def invoke(*args: str):
    return runner.invoke(app, list(args))


def test_version() -> None:
    result = invoke("--version")
    assert result.exit_code == 0
    assert "steb" in result.output


def test_run_fix_list_show_rm(steb_home: Path) -> None:
    fail = ["run", "-q", "--", sys.executable, "-c", "import json; json.loads('{')"]
    r1 = invoke(*fail)
    assert r1.exit_code == 1
    assert "recorded new error #1" in r1.output

    r2 = invoke(*fail)
    assert r2.exit_code == 1
    assert "seen this error before: #1, 2 times" in r2.output
    assert "not fixed yet" in r2.output

    assert invoke("fix", "1").exit_code == 2
    rf = invoke("fix", "1", "--note", "close the brace", "--url", "https://docs.python.org/3/")
    assert rf.exit_code == 0, rf.output
    assert "record is now resolved" in rf.output

    r3 = invoke(*fail)
    assert "last time you fixed it" in r3.output
    assert "close the brace" in r3.output

    rl = invoke("list")
    assert rl.exit_code == 0
    assert "#1" in rl.output and "fixed" in rl.output

    rs = invoke("show", "1")
    assert rs.exit_code == 0
    assert "JSONDecodeError" in rs.output
    assert "note: close the brace" in rs.output

    assert invoke("show", "99").exit_code == 1
    assert invoke("fix", "99", "--note", "x").exit_code == 1
    assert invoke("rm", "1", "--yes").exit_code == 0
    assert "no records" in invoke("list").output


def test_success_suggests_linking(steb_home: Path, tmp_path: Path) -> None:
    script = tmp_path / "flaky.py"
    script.write_text("raise RuntimeError('not yet')\n")
    cmd = ["run", "-q", "--", sys.executable, str(script)]
    assert invoke(*cmd).exit_code == 1
    script.write_text("print('ok')\n")
    out = invoke(*cmd)
    assert out.exit_code == 0
    assert "steb fix 1 --commit HEAD" in out.output


def test_run_unknown_command(steb_home: Path) -> None:
    out = invoke("run", "--", "definitely-not-a-command-xyz")
    assert out.exit_code == 127


def test_ingest_command(steb_home: Path, tmp_path: Path) -> None:
    kb = tmp_path / "kb.jsonl"
    kb.write_text(
        '{"id": 1, "title": "KeyError on config", "body": "KeyError: \'timeout\'",'
        ' "answer": "use config.get"}\n',
        encoding="utf-8",
    )
    r = invoke("ingest", str(kb), "--no-index")
    assert r.exit_code == 0, r.output
    assert "1 inserted" in r.output
    r = invoke("ingest", str(kb), "--no-index")
    assert "1 unchanged" in r.output
    assert invoke("ingest", str(kb), "--source", "reddit", "--no-index").exit_code == 2
    assert invoke("ingest", str(tmp_path / "nope.jsonl")).exit_code == 2
