"""Exercise the installed Agent operator outside the source tree."""

import json
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

from ra2_use import cli, run


def test_help_lists_all_commands(tmp_path):
    console = Path(sysconfig.get_path("scripts")) / "ra2-use.exe"
    for entry in ([sys.executable, "-m", "ra2_use"], [console]):
        result = subprocess.run([*entry, "--help"], cwd=tmp_path, capture_output=True, encoding="utf-8")
        assert result.returncode == 0, result.stderr
        for command in ("doctor", "run", "pair", "pool", "session", "verify", "report", "install-skill"):
            assert command in result.stdout
        pair_help = subprocess.run(
            [*entry, "pair", "--help"], cwd=tmp_path, capture_output=True, encoding="utf-8"
        )
        assert pair_help.returncode == 0, pair_help.stderr
        assert "--second-game" in pair_help.stdout and "--plans" in pair_help.stdout
        pool_help = subprocess.run(
            [*entry, "pool", "run", "--help"], cwd=tmp_path, capture_output=True, encoding="utf-8"
        )
        assert pool_help.returncode == 0 and "--queue-timeout" in pool_help.stdout and "--slot" in pool_help.stdout


def test_report_renders_installed_template(tmp_path):
    report = tmp_path / "report.json"
    report.write_text('{"engine_exit":"99","launcher_exit":4}', encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "ra2_use", "report", tmp_path], cwd=tmp_path, capture_output=True, encoding="utf-8"
    )
    assert result.returncode == 0, result.stderr
    page = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert '"engine_exit": "99"' in page
    assert '"launcher_exit": 4' in page


def test_verify_reports_missing_scenario_as_invalid_evidence(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "ra2_use", "verify", tmp_path], cwd=tmp_path, capture_output=True, encoding="utf-8"
    )
    assert result.returncode == 2
    assert "scenario.json" in result.stderr


def test_session_summary_prints_saved_result(tmp_path):
    (tmp_path / "session.json").write_text('{"result":"complete","protocol":1}', encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "ra2_use", "session", "--run", tmp_path, "summary"],
        cwd=tmp_path, capture_output=True, encoding="utf-8"
    )
    assert result.returncode == 0, result.stderr
    assert '"result": "complete"' in result.stdout


def test_run_requires_plan_or_live_session(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "ra2_use", "run"], cwd=tmp_path, capture_output=True, encoding="utf-8"
    )
    assert result.returncode == 2
    assert "--plan" in result.stderr and "--session" in result.stderr


@pytest.mark.parametrize("expected", [True, False])
def test_plan_console_only_quiets_confirmed_teardown(tmp_path, monkeypatch, capsys, expected):
    raw = dict(
        engine_exit="C0000005", launcher_exit=0xC0000005, clean_exit=False,
        expected_teardown=expected, known_exit_issue=expected, passed=expected,
        restored=True, errors=[] if expected else ["No game.ready"],
    )
    monkeypatch.setattr(run, "run_plan", lambda *args, **options: (tmp_path, raw))
    status = cli.main(["run", "--game", str(tmp_path), "--plan", "plan.json", "--out", str(tmp_path)])
    result = capsys.readouterr()
    shown = json.loads(result.out)
    assert shown["passed"] is expected and shown["report"]["restored"]
    assert status == (0 if expected else 1)
    if expected:
        assert "C0000005" not in result.out and "3221225477" not in result.out
        assert "known_exit_issue" not in shown["report"]
        assert not result.err
    else:
        assert shown["report"] == raw
    assert (raw["engine_exit"], raw["launcher_exit"]) == ("C0000005", 0xC0000005)
