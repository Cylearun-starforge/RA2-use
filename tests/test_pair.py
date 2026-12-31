"""Exercise the pair CLI on two isolated, inert installations."""

import hashlib
import json
import subprocess
import threading
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from ra2_use import cli, evidence, pair_check, pair_memory, run, window
from tests.test_ra2_run import SAMPLE_SPAWN_INI, synthetic_yr


@pytest.fixture
def lab(tmp_path, monkeypatch):
    first, second = tmp_path / "control", tmp_path / "candidate"
    out = tmp_path / "evidence"
    host = tmp_path / "RA2Use.dll"
    host.write_bytes("COMMANDLINK_QA_RUN".encode("utf-16-le"))
    recorder = tmp_path / "recorder.exe"
    recorder.touch()
    monkeypatch.setattr(evidence, "RECORDER", recorder)
    for game in (first, second):
        game.mkdir()
        (game / "Syringe.exe").touch()
        (game / "gamemd.exe").write_bytes(synthetic_yr())
        (game / "spawnmap.ini").touch()
        (game / "spawn.ini").write_bytes(SAMPLE_SPAWN_INI)
    spawner = b"inert test extension"
    monkeypatch.setitem(pair_check._SPAWNER_SHA256, len(spawner), hashlib.sha256(spawner).hexdigest())
    (second / "CnCNet-Spawner.dll").write_bytes(spawner)
    (second / "active.ini").write_bytes(b"[Debug]\r\nSkipCreateAppMutex=true\r\n")
    args = [
        "pair", "--game", str(first), "--second-game", str(second), "--second-ini", "active.ini",
        "--out", str(out), "--dll", str(host),
    ]
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: '"System","4","Services","0","24 K"\n')
    return SimpleNamespace(first=first, second=second, out=out, args=args)


def test_check_is_read_only_for_both_games(lab, capsys, monkeypatch):
    monkeypatch.setattr(pair_memory, "_memory_mib", lambda: (4321, 6789))
    monkeypatch.setattr("ra2_use.display.status", lambda: "off")
    monkeypatch.setattr("ra2_use.display._set_state", lambda *_: pytest.fail("Preflight changed display power"))
    assert cli.main([*lab.args, "--check", "--keep-display-on"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "pair_compatible"
    assert result["display"] == "off"
    assert result["memory"]["min_available_mib"] == 4321
    assert result["memory"]["min_commit_headroom_mib"] == 6789
    assert not lab.out.exists()
    for path in (lab.first, lab.second):
        assert not (path / "RA2Use.dll").exists()
        assert (path / "spawn.ini").read_bytes() == SAMPLE_SPAWN_INI


@pytest.mark.parametrize("memory", [(3199, 9000), (6000, 5499)])
def test_check_refuses_insufficient_headroom_before_staging(lab, capsys, monkeypatch, memory):
    monkeypatch.setattr(pair_memory, "_memory_mib", lambda: memory)
    assert cli.main([*lab.args, "--check"]) == 1
    assert "Insufficient memory" in capsys.readouterr().err
    assert not lab.out.exists()
    assert all(not (game / "RA2Use.dll").exists() for game in (lab.first, lab.second))


@pytest.fixture
def pair_host(lab, monkeypatch):
    """Model the two processes at the Windows boundary. No real HWNDs, quota changes or games."""
    lab.launches = []
    lab.commands = []
    lab.recorders = []
    lab.running = {}
    lab.fail_at = None
    lab.quota = []
    lab.played = []
    lab.busy = False
    lab.simultaneous = False
    both_stopping = threading.Barrier(2, timeout=3)

    def processes(*args, **kwargs):
        return '"System","4","Services","0","24 K"\n' + "".join(
            f'"{name}","{pid}","Console","1","100 K"\n' for pid, name in lab.running.items()
        )

    def launch(cmd, *, executable, cwd, env):
        folder = Path(env["COMMANDLINK_QA_RUN"])
        assert Path(cwd) in (lab.first, lab.second)
        assert (lab.first / "RA2Use.dll").is_file() and (lab.second / "RA2Use.dll").is_file()
        assert not (lab.out / "first/play.flag").exists()
        assert not (folder / "play.flag").exists()
        lab.launches.append(folder.name)
        lab.commands.append(cmd)
        if lab.fail_at == "start" and folder.name == "second":
            raise OSError("second start failed")
        pid = 11 if folder.name == "first" else 22
        lab.running.update({pid: "Syringe.exe", pid + 100: "gamemd.exe"})
        if lab.busy:
            lab.running[700] = "gamemd.exe"
        (folder / "game.ready").write_text(f"{pid + 200} {pid + 100}")
        (Path(cwd) / "Syringe.log").write_text("Done with exit code 0\n")
        (folder / "events.log").write_text(
            "native frame=0 ms=100 qa module base=0x70000000 size=0x00048000 name=CnCNet-Spawner.dll\n")
        (Path(cwd) / "debug.log").write_text(
            "[Spawner] Skip create AppMutex.\n"
            "[Spawner] Initialized YRpp Spawner (regular) Release Build 0.0.0.18\n"
            "Module CnCNet-Spawner.dll  base address : 0x70000000.\n"
            if lab.fail_at != "wrong-config" else "No active debug setting\n"
        )

        def poll():
            if (folder / "play.flag").exists() and not (folder / "result.txt").exists():
                if lab.fail_at == "waiting":
                    return
                live = Path(cwd) / "RA2Use/RA2Use.log"
                live.parent.mkdir(exist_ok=True)
                live.write_text("native frame=2 ms=1001 qa play\n")
                assert all((lab.out / name / "recording.ready").exists() for name in ("first", "second"))
                if lab.simultaneous or folder.name == "first" or (lab.out / "first/stop.flag").exists():
                    lab.played.append(folder.name)
                    if (folder / "plan.txt").exists():
                        due, verb, arg, _, _ = (folder / "plan.txt").read_text().split()
                        with (folder / "events.log").open("a", encoding="utf-8") as stream:
                            stream.write(f"native frame=45 ms=1300 qa action={verb} arg={arg} due={due} elapsed={due}\n")
                    (folder / "result.txt").write_text("complete")
                    evidence.write_json(folder / "session.json", {"pid": pid + 100, "result": "complete"})

        def wait(timeout):
            assert (folder / "stop.flag").is_file()
            if lab.simultaneous:
                both_stopping.wait()
            del lab.running[pid], lab.running[pid + 100]
            return 0

        return SimpleNamespace(pid=pid, poll=poll, wait=wait)

    def recorder(cmd, **kwargs):
        assert cmd[0] == str(evidence.RECORDER) and lab.launches == ["first", "second"]
        folder = Path(cmd[3])
        lab.recorders.append((int(cmd[1]), int(cmd[2]), folder.name))
        if lab.fail_at == "recorder" and folder.name == "second":
            raise OSError("cannot record second")
        (folder / "recording.ready").write_text("1000")
        (folder / "game.mp4").touch()
        pid = 300 + len(lab.recorders)
        lab.running[pid] = evidence.RECORDER.name

        def wait(timeout):
            assert (folder / "recording.stop").exists()
            del lab.running[pid]
            if lab.fail_at != "missing-capture" or folder.name != "second":
                evidence.write_json(folder / "capture.json", {
                    "version": 1, "samples": 25 if lab.fail_at == "short" else 24,
                    "fresh": 24, "duration_ms": 2000, "longest_gap_ms": 120,
                    **({} if lab.fail_at == "old-recorder" else {"nonblack": 24}),
                    "longest_gap_at_ms": 240, "screenshots": [],
                })
            return 0

        return SimpleNamespace(pid=pid, poll=lambda: None, wait=wait)

    class Child:
        pid = None

        def __init__(self, image):
            self.image = image

        def acquire(self, launcher, pid):
            self.pid = pid
            return pid == launcher.pid + 100

        def running_pid(self):
            return self.pid if self.pid in lab.running else None

        def stop(self):
            assert self.pid not in lab.running
            return False

        def close(self):
            pass

    state = dict(width=640, height=480, visible=True, foreground=False, minimized=False)
    monkeypatch.setattr(run, "GameProcess", Child)
    monkeypatch.setattr(run, "exclusive_run", nullcontext)
    monkeypatch.setattr(window, "foreground_window", lambda: 0)
    monkeypatch.setattr(window, "window_state", lambda h: dict(state))
    monkeypatch.setattr(window, "virtual_screen", lambda: (0, 0, 1920, 1080))
    monkeypatch.setattr(window, "owner", lambda hwnd: hwnd - 100)
    monkeypatch.setattr(window, "place", lambda h, pid, x, y: dict(state, x=x, y=y))
    monkeypatch.setattr(window, "_physical_pixels", lambda: nullcontext(False))
    monkeypatch.setattr(window, "launch", launch)
    monkeypatch.setattr(subprocess, "Popen", recorder)
    monkeypatch.setattr(subprocess, "check_output", processes)
    monkeypatch.setattr(evidence, "_decode_video", lambda path: (24, False))
    monkeypatch.setattr(pair_memory, "_memory_mib", lambda: (8000, 12000))
    monkeypatch.setattr(pair_memory.MemoryGuard, "observe_child",
                        lambda self, i, running_pid: lab.quota.append((i, running_pid())))
    return lab


def test_pair_session_is_independent_and_restores_each_copy(pair_host, capsys):
    lab = pair_host
    assert cli.main([*lab.args, "--session", "--timeout", "10"]) == 0
    messages = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert messages[0]["status"] == "pair_ready"
    assert messages[0]["first"]["pid"] == 111 and messages[0]["second"]["pid"] == 122
    assert lab.quota == [(0, 111), (1, 122)]
    assert lab.recorders == [(211, 111, "first"), (222, 122, "second")]
    assert lab.played == ["first", "second"] and not lab.running
    assert json.loads((lab.out / "pair.json").read_text(encoding="utf-8"))["passed"]
    for name, game in [("first", lab.first), ("second", lab.second)]:
        report = json.loads((lab.out / name / "report.json").read_text(encoding="utf-8"))
        assert report["restored"] and report["passed"]
        assert not (game / "RA2Use.dll").exists()
        assert (game / "spawn.ini").read_bytes() == SAMPLE_SPAWN_INI


def test_required_debug_setting_must_be_observed_in_running_game(pair_host):
    lab = pair_host
    lab.fail_at = "wrong-config"
    assert cli.main([*lab.args, "--session", "--timeout", "10"]) == 1
    summary = json.loads((lab.out / "pair.json").read_text(encoding="utf-8"))
    assert summary["first"]["passed"] and not summary["second"]["passed"]
    second = json.loads((lab.out / "second/report.json").read_text(encoding="utf-8"))
    assert any("Spawner" in error for error in second["errors"])


def test_pair_releases_the_shared_display_request_after_a_failed_start(pair_host, monkeypatch):
    changes = []
    monkeypatch.setattr("ra2_use.display._set_state", lambda flags: changes.append(flags) or 0x80000000)
    pair_host.fail_at = "start"
    assert cli.main([*pair_host.args, "--session", "--keep-display-on"]) == 1
    assert changes == [0x80000002, 0x80000000]


def test_slow_first_shutdown_does_not_block_second_recorder_or_game(pair_host):
    pair_host.simultaneous = True
    assert cli.main([*pair_host.args, "--session", "--timeout", "10"]) == 0
    assert not pair_host.running


def test_pair_tracks_recorders_by_the_configured_executable(pair_host, tmp_path, monkeypatch):
    binary = tmp_path / "custom-recorder.exe"
    binary.touch()
    monkeypatch.setattr(evidence, "RECORDER", binary)
    assert cli.main([*pair_host.args, "--session", "--timeout", "10"]) == 0


def test_no_play_if_second_encoder_exhausts_headroom(pair_host, monkeypatch):
    def resources():
        return (640, 3000) if len(pair_host.recorders) == 2 else (7000, 12000)

    monkeypatch.setattr(pair_memory, "_memory_mib", resources)
    assert cli.main([*pair_host.args, "--session", "--timeout", "10"]) == 1
    assert not list(pair_host.out.glob("*/play.flag"))
    assert not pair_host.running


def test_session_does_not_announce_ready_until_the_engines_start(pair_host, capsys):
    pair_host.fail_at = "waiting"
    assert cli.main([*pair_host.args, "--session", "--timeout", "1"]) == 1
    assert "pair_ready" not in capsys.readouterr().out
    assert not pair_host.running


@pytest.mark.parametrize("problem", ["missing-capture", "short", "old-recorder"])
def test_pair_requires_two_complete_capture_records(pair_host, problem):
    pair_host.fail_at = problem
    assert cli.main([*pair_host.args, "--session", "--timeout", "10"]) == 1
    record = json.loads((pair_host.out / "second/report.json").read_text(encoding="utf-8"))
    assert not record["passed"] and any("capture.json" in msg for msg in record["errors"])


def test_pair_fails_if_decoder_detects_black_video_despite_fresh_samples(pair_host, monkeypatch):
    monkeypatch.setattr(evidence, "_decode_video", lambda folder: (24, folder.name == "second"))
    assert cli.main([*pair_host.args, "--session"]) == 1
    result = json.loads((pair_host.out / "pair.json").read_text(encoding="utf-8"))
    assert result["first"]["passed"] and not result["second"]["passed"] and not result["passed"]
    report = json.loads((pair_host.out / "second/report.json").read_text(encoding="utf-8"))
    assert report["black_video"] and report["decoded_frames"] == 24
    assert not report["scenario_passed"] and report["restored"]


@pytest.mark.parametrize("failed", ["start", "recorder", "busy"])
def test_failures_before_ready_restore_both_without_playing_or_stopping_a_stranger(pair_host, failed):
    lab = pair_host
    lab.fail_at = failed
    lab.busy = failed == "busy"
    assert cli.main([*lab.args, "--session", "--timeout", "10"]) == 1
    assert lab.launches == (["first"] if lab.busy else ["first", "second"])
    assert lab.running == ({700: "gamemd.exe"} if lab.busy else {})
    assert not lab.played and not list(lab.out.glob("*/play.flag"))
    assert not json.loads((lab.out / "pair.json").read_text(encoding="utf-8"))["passed"]
    for key, game in (("first", lab.first), ("second", lab.second)):
        record = json.loads((lab.out / key / "report.json").read_text(encoding="utf-8"))
        assert record["restored"] and not record["passed"]
        assert not (game / "RA2Use.dll").exists()
        assert (game / "spawn.ini").read_bytes() == SAMPLE_SPAWN_INI


def test_pair_plans_have_separate_replayable_evidence(pair_host, tmp_path):
    lab = pair_host
    plans = [tmp_path / "one.json", tmp_path / "two.json"]
    for i, plan in enumerate(plans):
        evidence.write_json(plan, {"steps": [[i + 1, "end"]]})
    assert cli.main([*lab.args, "--plans", *map(str, plans)]) == 0
    for i, name in enumerate(("first", "second")):
        folder = lab.out / name
        assert (folder / "scenario.json").read_bytes() == plans[i].read_bytes()
        assert (folder / "plan.txt").read_text() == f"{i + 1} end - 0 0\n"
        assert cli.main(["verify", str(folder)]) == 0


def test_mismatched_samples_also_fail_offline_plan_verification(pair_host, tmp_path):
    pair_host.fail_at = "short"
    plan = tmp_path / "check.json"
    evidence.write_json(plan, {"steps": [[5, "end"]]})
    assert cli.main([*pair_host.args, "--plans", str(plan), str(plan)]) == 1
    first = pair_host.out / "first"
    assert cli.main(["verify", str(first)]) == 1
    report = json.loads((first / "report.json").read_text(encoding="utf-8"))
    assert not report["capture"]["live"] and report["capture"]["sample_mismatch"]


def test_interrupt_after_queueing_cannot_close_one_game_from_two_threads(pair_host, monkeypatch):
    from ra2_use import pair

    entered, raced = threading.Event(), threading.Event()
    original = pair.ThreadPoolExecutor.submit
    requested = []
    overlap = []

    def wait_in_cleanup():
        entered.set()
        if raced.wait(0.5):
            overlap.append(True)

    def submit(pool, close):
        if not requested:
            requested.append(close)
            # Leave the worker between two cleanup callbacks when Ctrl+C arrives.
            owner = close.__self__
            stack = getattr(owner, "stack", owner)
            stack.callback(raced.set)
            stack.callback(wait_in_cleanup)
            original(pool, close)
            assert entered.wait(2)
            raise KeyboardInterrupt
        return original(pool, close)

    monkeypatch.setattr(pair.ThreadPoolExecutor, "submit", submit)
    assert cli.main([*pair_host.args, "--session", "--timeout", "8"]) == 130
    assert not overlap and not pair_host.running
    summary = json.loads((pair_host.out / "pair.json").read_text(encoding="utf-8"))
    assert not summary["passed"] and "KeyboardInterrupt" in summary["error"]


def test_ares_affinity_only_applies_to_the_requested_second_copy(pair_host, monkeypatch):
    monkeypatch.setattr("os.cpu_count", lambda: 8)
    applied = []

    def apply_mask(self, index, running_pid, mask):
        applied.append((index, running_pid(), mask))
        return mask

    monkeypatch.setattr(pair_memory.MemoryGuard, "set_affinity", apply_mask, raising=False)
    for mask in ("0", "3", "256"):
        with pytest.raises(SystemExit):
            cli.main([*pair_host.args, "--session", "--second-affinity", mask])
    assert not pair_host.launches
    assert cli.main([*pair_host.args, "--session", "--second-affinity", "4"]) == 0
    assert "-AFFINITY" not in pair_host.commands[0]
    assert "-AFFINITY:4" in pair_host.commands[1]
    assert applied == [(1, 122, 4)]


def test_screen_sized_first_window_fits_the_primary_screen(pair_host, monkeypatch):
    monkeypatch.setattr(window, "virtual_screen", lambda: (0, 0, 640, 480))
    positions = []

    def place(hwnd, pid, x, y):
        positions.append((x, y))
        return window.window_state(hwnd)

    monkeypatch.setattr(window, "place", place)
    assert cli.main([*pair_host.args, "--session", "--timeout", "10"]) == 0
    assert positions == [(0, 0), (0, 0)]
