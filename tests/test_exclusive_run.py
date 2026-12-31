"""Concurrent CLI runs use separate synthetic game directories, never game binaries."""

import subprocess
import sys
from pathlib import Path

import pytest

from ra2_use import cli, evidence
from ra2_use.exclusive import exclusive_run
from tests.test_ra2_run import SAMPLE_SPAWN_INI, synthetic_yr


@pytest.fixture
def session_args(tmp_path, monkeypatch):
    game = tmp_path / "First"
    game.mkdir()
    (game / "gamemd.exe").write_bytes(synthetic_yr())
    (game / "Syringe.exe").touch()
    (game / "spawnmap.ini").touch()
    (game / "spawn.ini").write_bytes(SAMPLE_SPAWN_INI)
    dll = tmp_path / "RA2Use.dll"
    dll.write_bytes("COMMANDLINK_QA_RUN".encode("utf-16-le"))
    recorder = tmp_path / "recorder.exe"
    recorder.touch()
    monkeypatch.setattr(evidence, "RECORDER", recorder)
    return [
        "run",
        "--session",
        "--game",
        str(game),
        "--dll",
        str(dll),
        "--out",
        str(tmp_path / "session-run"),
    ]


@pytest.mark.parametrize("phase", ["preflight", "cleanup"])
def test_session_blocks_another_plan(session_args, tmp_path, monkeypatch, capsys, phase):
    plan = tmp_path / "plan.json"
    plan.write_text('{"steps":[[0,"end"]]}')
    second = tmp_path / "Second"
    second.mkdir()
    contender = None

    def try_plan():
        nonlocal contender
        contender = subprocess.run(
            [
                sys.executable,
                "-m",
                "ra2_use",
                "run",
                "--plan",
                plan,
                "--game",
                second,
                "--out",
                tmp_path / "plan-run",
            ],
            capture_output=True,
            encoding="utf-8",
            timeout=10,
        )

    unlink = Path.unlink

    def remove(path, *args, **kwargs):
        if path == tmp_path / "First" / "RA2Use.dll":
            try_plan()
        return unlink(path, *args, **kwargs)

    def tasklist(*args, **kwargs):
        if phase == "preflight":
            try_plan()
            return '"Syringe.exe","123","Console","1","5,220 K"\n'
        return '"系统,应用","123","服务","0","5,220 K"\n'

    popen = subprocess.Popen

    def launch(*args, **kwargs):
        if "executable" in kwargs:
            raise OSError("synthetic launch failure")
        return popen(*args, **kwargs)

    monkeypatch.setattr(Path, "unlink", remove)
    monkeypatch.setattr(subprocess, "Popen", launch)
    monkeypatch.setattr(subprocess, "check_output", tasklist)
    assert cli.main(session_args) == 1
    expected = "Syringe.exe" if phase == "preflight" else "synthetic launch failure"
    assert expected in capsys.readouterr().err
    assert contender.returncode == 1
    assert "another QA run" in contender.stderr
    assert not any(second.iterdir())
    assert not list((tmp_path / "plan-run").glob("*"))


def test_pair_obeys_the_same_machine_lock_before_any_staging(tmp_path):
    first, second, out = (tmp_path / name for name in ("one", "two", "evidence"))
    with exclusive_run():
        contender = subprocess.run(
            [sys.executable, "-m", "ra2_use", "pair", "--game", first, "--second-game", second,
             "--out", out, "--session"],
            cwd=tmp_path, capture_output=True, encoding="utf-8", timeout=10,
        )
    assert contender.returncode == 1 and "another QA run" in contender.stderr
    assert not any(tmp_path.iterdir())


def test_abrupt_cli_exit_allows_a_fresh_process_check(session_args, tmp_path, monkeypatch, capsys):
    crash = """
import os, subprocess
from ra2_use import cli
subprocess.check_output = lambda *args, **kwargs: os._exit(33)
raise SystemExit(cli.main())
"""
    child = subprocess.run([sys.executable, "-c", crash, *session_args], timeout=10)
    assert child.returncode == 33
    busy = '"GameMD.exe","321","控制台","1","5,220 K"\n'
    monkeypatch.setattr(subprocess, "check_output", lambda *args, **kwargs: busy)
    assert cli.main([*session_args[:-1], str(tmp_path / "retry")]) == 1
    assert "GameMD.exe" in capsys.readouterr().err


@pytest.mark.parametrize("output", ["", "错误: 拒绝访问。\n", '"System","4","服务","0","9 K"\n"game'])
def test_run_refuses_an_unreadable_process_list(session_args, tmp_path, monkeypatch, capsys, output):
    monkeypatch.setattr(subprocess, "check_output", lambda *args, **kwargs: output)
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("unsafe launch"))
    assert cli.main(session_args) == 1
    assert "Failed to list running processes" in capsys.readouterr().err
    assert not (tmp_path / "session-run" / "stage.json").exists()
