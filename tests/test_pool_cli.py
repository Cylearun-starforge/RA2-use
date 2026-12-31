"""Exercise the real queue and reversible staging against inert games and synthetic captures."""

import hashlib
import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from ra2_use import (
    cli,
    display,
    evidence,
    exclusive,
    game_process,
    pair_check,
    pair_memory,
    pool_capacity,
    pool_queue,
    preflight,
    run,
    window,
)
from ra2_use.pool_config import load_config
from tests.test_ra2_run import SAMPLE_SPAWN_INI, synthetic_yr


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setattr(exclusive, "RUN_LOCK", rf"Local\ra2-pool-test-{uuid4().hex}")
    monkeypatch.setattr(pool_queue, "STATE_ROOT", tmp_path / "registry")
    monkeypatch.setattr(window, "launch", lambda *a, **k: pytest.fail("Real launch attempted"))
    monkeypatch.setattr(window, "foreground_window", lambda: 0)
    monkeypatch.setattr(window, "_clip_rect", lambda: (0, 0, 1920, 1080))
    monkeypatch.setattr(window, "_desktop_rect", lambda: (0, 0, 1920, 1080))
    monkeypatch.setattr(display, "status", lambda: "on")
    monkeypatch.setattr(display, "_set_state", lambda flags: pytest.fail("Display request without opt-in"))
    monkeypatch.setattr(pool_capacity, "sample", lambda: pool_capacity.Capacity(5000, 8000, 10))
    monkeypatch.setattr(pair_memory, "_memory_mib", lambda: (5000, 8000))
    monkeypatch.setattr(evidence, "_decode_video", lambda path: (24, False))
    recorder = tmp_path / "recorder.exe"
    recorder.touch()
    monkeypatch.setattr(evidence, "RECORDER", recorder)
    host = tmp_path / "control.dll"
    host.write_bytes(preflight.QA_MARKER_BYTES)
    ext = b"synthetic extension"
    monkeypatch.setitem(pair_check._SPAWNER_SHA256, len(ext), hashlib.sha256(ext).hexdigest())
    paths = [tmp_path / name for name in ("A", "B", "C")]
    engine = synthetic_yr()
    for folder in paths:
        folder.mkdir()
        (folder / "Syringe.exe").touch()
        (folder / "gamemd.exe").write_bytes(engine)
        (folder / "spawnmap.ini").touch()
        (folder / "spawn.ini").write_bytes(SAMPLE_SPAWN_INI)
        if folder != paths[0]:
            (folder / "CnCNet-Spawner.dll").write_bytes(ext)
            (folder / "RA2MD.ini").write_text("[Debug]\nSkipCreateAppMutex=true\n")
    config = tmp_path / "pool.json"
    config.write_text(json.dumps({"version": 1, "slots": [{"name": p.name, "game": p.name} for p in paths]}))
    monkeypatch.setenv("RA2_USE_POOL", str(config))
    out = tmp_path / "result"
    plan = tmp_path / "plan.json"
    plan.write_text('{"steps":[[5,"end"]]}')
    lab = SimpleNamespace(
        paths=paths, out=out, plan=plan, config=config, dll=host, processes={}, started=[],
        args=["pool", "run", "--out", str(out), "--dll", str(host)], failure=None,
    )
    monkeypatch.setattr(preflight, "qa_processes", lambda name: dict(lab.processes))
    monkeypatch.setattr(game_process, "live_identity", lambda pid: (lab.processes[pid], pid * 100))
    return lab


@pytest.fixture
def host(lab, monkeypatch):
    """Fake the OS launch/recording boundaries. Keep file handling, leases, reports and checks real."""
    @contextmanager
    def launch(staged, **options):
        folder = staged.run_dir
        assert (staged.game_dir / "RA2Use.dll").read_bytes() == preflight.QA_MARKER_BYTES
        assert not (folder / "play.flag").exists()
        lab.started.append(staged.game_dir.name)
        if lab.failure == "startup":
            raise OSError("Synthetic startup failure")
        lab.processes.update({10: "syringe.exe", 11: "gamemd.exe"})
        (folder / "game.ready").write_text("12 11")
        (staged.game_dir / "Syringe.log").write_text("Done with exit code 0\n")
        (staged.game_dir / "debug.log").write_text(
            "[Spawner] Skip create AppMutex.\n"
            "[Spawner] Initialized YRpp Spawner (regular) Release Build 0.0.0.17\n"
            "Module CnCNet-Spawner.dll  base address : 0x70000000.\n"
            if lab.failure != "ini" else "Unexpected debug settings\n"
        )
        live = staged.game_dir / "RA2Use/RA2Use.log"
        live.parent.mkdir(exist_ok=True)
        live.write_text("native frame=0 ms=100 qa module base=0x70000000 size=0x00048000 name=CnCNet-Spawner.dll\n")

        def poll():
            if not (folder / "play.flag").exists() or (folder / "result.txt").exists():
                return
            assert (folder / "recording.ready").exists()
            if lab.failure == "interrupt":
                raise KeyboardInterrupt()
            with live.open("a") as log:
                log.write("native frame=1 ms=200 qa play\n")
                if (folder / "plan.txt").exists():
                    log.write("native frame=6 ms=500 qa action=end arg=- due=5 elapsed=5\n")
                else:
                    evidence.write_json(folder / "session.json", {"pid": 11, "result": "complete"})
            (folder / "result.txt").write_text("complete")

        info = run.LiveRunInfo(folder, 12, 11, {"place_error": None}, SimpleNamespace(pid=10, poll=poll), 0)
        info.running_pid = lambda: 11
        try:
            yield info
        finally:
            staged.launcher_exit = 0
            del lab.processes[10], lab.processes[11]

    @contextmanager
    def record(staged, info, **kwargs):
        folder = staged.run_dir
        lab.processes[13] = "recorder.exe"
        (folder / "recording.ready").write_text("100")
        if lab.failure == "unknown":
            lab.processes[77] = "gamemd.exe"
        try:
            yield SimpleNamespace(pid=13, poll=lambda: None)
        finally:
            if lab.failure == "stop-interrupt":
                def wait(timeout):
                    if timeout > 5:
                        raise KeyboardInterrupt()
                    return 1

                run._stop_recorder(staged, SimpleNamespace(wait=wait, kill=lambda: None))
            del lab.processes[13]
            (folder / "game.mp4").touch()
            if lab.failure != "capture":
                evidence.write_json(folder / "capture.json", {
                    "version": 1, "samples": 24, "fresh": 24, "nonblack": 24, "duration_ms": 2000,
                    "longest_gap_ms": 90, "longest_gap_at_ms": 120, "screenshots": [],
                })

    monkeypatch.setattr(run, "_active_game", launch)
    monkeypatch.setattr(run, "_recording", record)
    monkeypatch.setattr(window, "owner", lambda h: 11)
    monkeypatch.setattr(window, "window_state", lambda h: dict(visible=True, minimized=False, foreground=False))
    return lab


def messages(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def test_checks_and_status_are_read_only(lab, capsys):
    assert cli.main(["pool", "check", "--config", str(lab.config), "--dll", str(lab.dll)]) == 0
    assert messages(capsys)[0]["status"] == "pool_compatible"
    assert cli.main(["pool", "status"]) == 0
    status = messages(capsys)[0]
    assert status["max_parallel"] == 2 and len(status["slots"]) == 3
    assert status["active_count"] == status["queued_count"] == 0
    assert not pool_queue.STATE_ROOT.exists()
    assert not exclusive.exists(exclusive.RUN_LOCK)
    assert not lab.out.exists()


def test_check_reports_an_invalid_slot(lab, capsys):
    (lab.paths[1] / "RA2MD.ini").write_text("[Debug]\nForceMultiplayer=true")
    assert cli.main(["pool", "check", "--dll", str(lab.dll)]) == 1
    result = messages(capsys)[0]
    assert result["status"] == "pool_unavailable" and "invalid_slot" in result["blockers"]
    assert "ForceMultiplayer" in result["slots"][1]["error"]
    assert not pool_queue.STATE_ROOT.exists()


def test_plan_uses_the_requested_copy_and_keeps_ordinary_verification(host, capsys):
    assert cli.main([*host.args, "--plan", str(host.plan), "--slot", "c"]) == 0
    progress = messages(capsys)
    assert [event["status"] for event in progress] == ["pool_acquired", "plan_ready", "pool_finished"]
    assert host.started == ["C"] and not host.processes
    summary = json.loads((host.out / "pool.json").read_text(encoding="utf-8"))
    assert summary["slot"] == "C" and summary["passed"] and summary["restored"]
    assert not exclusive.exists(exclusive.RUN_LOCK)
    assert cli.main(["verify", str(host.out)]) == 0


def test_interactive_request_uses_another_free_slot_without_touching_the_owner(host, tmp_path, capsys):
    cfg = load_config(host.config)
    with pool_queue.request(cfg, tmp_path / "elsewhere") as peer:
        assert not peer.claim([])
        host.processes[27] = "gamemd.exe"
        peer.running([{"name": "gamemd.exe", "pid": 27, "birth": 2700}])
        (host.paths[0] / "RA2Use.dll").write_bytes(b"belongs to someone else")
        assert cli.main([*host.args, "--session"]) == 0
        progress = messages(capsys)
        assert [event["status"] for event in progress] == ["pool_acquired", "session_ready", "pool_finished"]
        assert progress[1]["slot"] == "B" and Path(progress[1]["run_dir"]) == host.out
        assert (host.paths[0] / "RA2Use.dll").read_bytes() == b"belongs to someone else"
        assert host.processes == {27: "gamemd.exe"}
        assert len(pool_queue.snapshot(cfg).active) == 1
    assert not exclusive.exists(exclusive.RUN_LOCK)


@pytest.mark.parametrize(("sample", "reason"), [
    ((6000, 8000, 95), "cpu_busy"), ((1999, 4000, 5), "low_memory"),
    ((4000, 3299, 5), "low_commit"), ((4000, 8000, None), "cpu_unknown"),
])
def test_nonblocking_admission_fails_before_staging(lab, monkeypatch, capsys, sample, reason):
    monkeypatch.setattr(pool_capacity, "sample", lambda: pool_capacity.Capacity(*sample))
    assert cli.main([*lab.args, "--session", "--queue-timeout", "0"]) == 3
    assert messages(capsys)[0]["blockers"] == [reason]
    assert not lab.out.exists() and not pool_queue.snapshot(load_config(lab.config)).waiting
    assert not exclusive.exists(exclusive.RUN_LOCK)


def test_retries_when_cpu_becomes_available(host, monkeypatch, capsys):
    samples = iter([99, 10, 12])
    monkeypatch.setattr(pool_capacity, "sample", lambda: pool_capacity.Capacity(5000, 8000, next(samples)))
    assert cli.main([*host.args, "--session", "--queue-timeout", "5"]) == 0
    progress = messages(capsys)
    assert progress[0]["status"] == "pool_waiting" and progress[0]["blockers"] == ["cpu_busy"]
    assert progress[-1]["passed"] and host.started == ["A"]


def test_late_capacity_does_not_revive_an_expired_ticket(host, monkeypatch, capsys):
    from ra2_use import pool

    now = [10]

    def sample():
        now[0] += 2
        return pool_capacity.Capacity(4000, 4000, 2)

    monkeypatch.setattr(pool_capacity, "sample", sample)
    monkeypatch.setattr(pool, "time", SimpleNamespace(monotonic=lambda: now[0]))
    assert cli.main([*host.args, "--session", "--queue-timeout", "1"]) == 3
    assert messages(capsys)[-1]["status"] == "pool_timeout"
    assert not host.started and not host.out.exists()
    assert not exclusive.exists(exclusive.RUN_LOCK)


def test_admission_rechecks_deadline_after_process_scan(host, monkeypatch, capsys):
    from ra2_use import pool

    now = [10]

    def slow_snapshot(recorder):
        now[0] += 10
        return {}

    monkeypatch.setattr(preflight, "qa_processes", slow_snapshot)
    monkeypatch.setattr(pool, "time", SimpleNamespace(monotonic=lambda: now[0]))
    assert cli.main([*host.args, "--session", "--queue-timeout", "2"]) == 3
    assert messages(capsys)[-1]["status"] == "pool_timeout"
    assert not host.started and not host.out.exists() and not exclusive.exists(exclusive.RUN_LOCK)


def test_second_sample_catches_a_drop_during_preflight_before_writing(host, monkeypatch, capsys):
    samples = iter([pool_capacity.Capacity(4000, 5000, 5), pool_capacity.Capacity(1700, 3000, 90)])
    monkeypatch.setattr(pool_capacity, "sample", lambda: next(samples))
    assert cli.main([*host.args, "--session", "--queue-timeout", "0"]) == 3
    assert messages(capsys)[0]["blockers"] == ["cpu_busy", "low_memory", "low_commit"]
    assert not host.started and not host.out.exists()
    assert not exclusive.exists(exclusive.RUN_LOCK)


@pytest.mark.parametrize("peer_closing", [True, False])
def test_transient_decoder_pid_must_exit_before_play(host, tmp_path, monkeypatch, peer_closing):
    cfg = load_config(host.config)
    with pool_queue.request(cfg, tmp_path / "other", "C") as peer:
        assert not peer.claim([])
        peer.running([])
        observations = []

        def transient_verify(recorder):
            if 13 in host.processes and len(observations) < 2:
                if peer_closing and not observations:
                    peer.closing()
                assert not (host.out / "play.flag").exists()
                observations.append("decoding")
                host.processes[37] = recorder.name
            else:
                host.processes.pop(37, None)
            return dict(host.processes)

        monkeypatch.setattr(preflight, "qa_processes", transient_verify)
        assert cli.main([*host.args, "--session", "--timeout", "6"]) == 0
        assert len(observations) == 2


def test_lost_file_restoration_blocks_reuse_even_without_dll_or_backup(host, monkeypatch, capsys):
    replace = Path.replace

    def broken_restore(source, target):
        if Path(target) == host.paths[0] / "spawn.ini":
            # Simulate a failed post-restore hash check after consuming the backup.
            result = replace(source, target)
            result.write_bytes(SAMPLE_SPAWN_INI + b"; changed by another application")
            return result
        return replace(source, target)

    monkeypatch.setattr(Path, "replace", broken_restore)
    assert cli.main([*host.args, "--session", "--slot", "A"]) == 1
    assert not messages(capsys)[-1]["restored"]
    slot = host.paths[0]
    assert not (slot / "RA2Use.dll").exists() and not list(slot.glob("*.bak"))
    pending = slot / preflight.PENDING_RESTORE
    assert pending.read_text(encoding="utf-8") == str(host.out)
    assert cli.main([*host.args[:3], str(host.out.parent / "other"), *host.args[4:],
                     "--session", "--slot", "A"]) == 1
    assert "restore" in capsys.readouterr().err.lower() and host.started == ["A"]
    assert preflight.Inspection(slot, host.dll, evidence.RECORDER).report["errors"]
    assert pending.is_file()


def test_report_error_leaves_terminal_summary_and_releases_the_slot(host, monkeypatch, capsys):
    def fail(folder):
        raise OSError("cannot render the page")

    monkeypatch.setattr(evidence, "render_report", fail)
    assert cli.main([*host.args, "--session"]) == 1
    last = messages(capsys)[-1]
    assert last["status"] == "pool_finished" and not last["passed"] and last["restored"]
    assert "cannot render the page" in last["errors"][0]
    assert not json.loads((host.out / "pool.json").read_text(encoding="utf-8"))["passed"]
    assert not (host.paths[0] / preflight.PENDING_RESTORE).exists()
    assert not exclusive.exists(exclusive.RUN_LOCK)


def test_status_and_run_refuse_a_registry_root_overlapping_the_config(lab, monkeypatch):
    monkeypatch.setattr(pool_queue, "STATE_ROOT", lab.config.parent)
    for args in (["pool", "check", "--dll", str(lab.dll)], ["pool", "status"], [*lab.args, "--session"]):
        assert cli.main(args) == 1
    assert not lab.out.exists() and not list(lab.config.parent.glob("*.sqlite3*"))


def test_registry_junction_into_a_copy_must_never_create_pool_files(lab):
    from tests.test_pool_config import _junction

    debug = lab.paths[0] / "Debug"
    debug.mkdir()
    _junction(pool_queue.STATE_ROOT, debug)
    assert cli.main(["pool", "check", "--dll", str(lab.dll)]) == 1
    assert cli.main(["pool", "status"]) == 1
    assert cli.main([*lab.args, "--session"]) == 1
    assert not list(debug.iterdir())


def test_interrupt_while_stopping_is_reported_after_restoration(host, capsys):
    host.failure = "stop-interrupt"
    assert cli.main([*host.args, "--session"]) == 130
    summary = messages(capsys)[-1]
    assert not summary["passed"] and summary["restored"] and not host.processes
    assert (host.paths[0] / "spawn.ini").read_bytes() == SAMPLE_SPAWN_INI
    assert not (host.paths[0] / preflight.PENDING_RESTORE).exists()
    assert not exclusive.exists(exclusive.RUN_LOCK)


@pytest.mark.parametrize("relative", [
    "RA2Use.dll", ".spawn.ini." + "0" * 32 + ".bak", "Debug/.debug.log." + "1" * 32 + ".bak",
])
def test_interrupted_staging_is_left_untouched_and_another_copy_can_run(host, relative, capsys):
    leftover = host.paths[0] / relative
    leftover.parent.mkdir(exist_ok=True)
    leftover.write_bytes(b"preserve")
    assert cli.main([*host.args, "--session", "--slot", "A"]) == 1
    assert not host.started and not host.out.exists()
    assert "restore" in capsys.readouterr().err.lower()
    assert cli.main(["pool", "status"]) == 0
    assert [s["state"] for s in messages(capsys)[0]["slots"]] == ["needs_restore", "idle", "idle"]
    assert cli.main([*host.args, "--session", "--queue-timeout", "0"]) == 0
    assert host.started == ["B"] and leftover.read_bytes() == b"preserve"
    assert not (host.paths[0] / "RA2Use").exists()
    assert messages(capsys)[0]["skipped"] == ["A"]


def test_residual_backup_in_every_slot_fails_without_staging(lab, capsys):
    for slot in lab.paths:
        (slot / (".ddraw.ini." + "1" * 32 + ".bak")).touch()
    assert cli.main([*lab.args, "--session"]) == 1
    assert "restore" in capsys.readouterr().err.lower()
    assert not lab.out.exists()
    assert cli.main(["pool", "status"]) == 0
    assert "no_clean_slot" in messages(capsys)[0]["blockers"]


def test_unrelated_process_is_never_claimed_or_stopped(lab, capsys):
    lab.processes[70] = "gamemd.exe"
    assert cli.main([*lab.args, "--session", "--queue-timeout", "0"]) == 3
    assert messages(capsys)[0]["blockers"] == ["external_process"]
    assert lab.processes == {70: "gamemd.exe"} and not lab.out.exists()
    assert not exclusive.exists(exclusive.RUN_LOCK)


@pytest.mark.parametrize("failure", ["startup", "capture", "ini", "interrupt", "unknown"])
def test_failing_request_restores_the_copy_and_returns_its_slot(host, failure, capsys):
    host.failure = failure
    assert cli.main([*host.args, "--session", "--slot", "B"]) == (130 if failure == "interrupt" else 1)
    summary = messages(capsys)[-1]
    assert not summary["passed"] and summary["restored"]
    assert (host.paths[1] / "spawn.ini").read_bytes() == SAMPLE_SPAWN_INI
    assert not (host.paths[1] / "RA2Use.dll").exists()
    assert not exclusive.exists(exclusive.RUN_LOCK)
    assert not pool_queue.snapshot(load_config(host.config)).active
    if failure == "unknown":
        assert not (host.out / "play.flag").exists()
        assert host.processes == {77: "gamemd.exe"}
