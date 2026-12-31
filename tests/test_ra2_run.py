"""Tests for the standalone QA runner (ra2-use run): Plan compilation and crash-safe staging."""

import hashlib
import json
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from ra2_use import cli, window
from ra2_use import evidence as ra2_use
from ra2_use import run as ra2_run

SAMPLE_SPAWN_INI = (
    "[Settings]\r\n"
    "Scenario=spawnmap.ini\r\n"
    "GameMode=1\r\n"
    "GameSpeed=1\r\n"
    "PlayerCount=1\r\n"
    "Credits=10000\r\n"
    "UnitCount=0\r\n"
    "AIPlayers=1\r\n"
    "Side=0\r\n"
    "IsSpectator=False\r\n"
    "\r\n"
    "[SpawnLocations]\r\n"
    "Multi1=0\r\n"
    "Multi2=1\r\n"
).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


class TestCompilePlan:
    def test_compiles_all_legacy_and_native_action_kinds_round_trip(self, tmp_path):
        spec = {
            "steps": [
                [0, "select", "AMCV"],
                [5, "key", "F9"],
                [10, "move", 300, 400],
                [15, "click", 123, 534],
                [20, "hover", "AMCV", 0, 0],
                [25, "map", "AMCV", 1, 0],
                [30, "select-id", "11"],
                [35, "select-add", "12,13"],
                [40, "deploy"],
                [45, "move-to", 45, 52],
                [50, "attack-id", "77"],
                [55, "produce", "GAPOWR"],
                [60, "place", "GAPOWR", 46, 53],
                [65, "state", "snap1"],
                [70, "dump", "shot1"],
                [75, "end"],
            ],
            "checks": [],
        }
        plan_text = ra2_run.compile_plan(spec)
        (tmp_path / "plan.txt").write_text(plan_text, encoding="ascii")
        assert list(ra2_use.recorded_steps(tmp_path)) == spec["steps"]

    def test_rejects_non_increasing_frames_or_missing_end(self):
        with pytest.raises(ValueError):
            ra2_run.compile_plan({"steps": [[10, "deploy"], [10, "end"]]})
        with pytest.raises(ValueError):
            ra2_run.compile_plan({"steps": [[0, "deploy"]]})

    def test_rejects_dash_placeholder_and_dots_in_labels_while_allowing_dots_in_types(self, tmp_path):
        for bad_step in [
            [0, "select", "-"],
            [0, "dump", "-"],
            [0, "state", "-"],
            [0, "produce", "-"],
            [0, "hover", "-", 0, 0],
            [0, "map", "-", 1, 0],
            [0, "place", "-", 10, 10],
            [0, "dump", "a.b"],
            [0, "state", "a.b"],
        ]:
            with pytest.raises(ValueError):
                ra2_run.compile_plan({"steps": [bad_step, [5, "end"]]})

        dotted_types = {
            "steps": [
                [0, "select", "MOD.AMCV"],
                [5, "hover", "MOD.AMCV", 0, 0],
                [10, "map", "MOD.AMCV", 1, 0],
                [15, "produce", "MOD.POWR"],
                [20, "place", "MOD.POWR", 40, 50],
                [25, "end"],
            ],
        }
        plan_text = ra2_run.compile_plan(dotted_types)
        (tmp_path / "plan.txt").write_text(plan_text, encoding="ascii")
        assert list(ra2_use.recorded_steps(tmp_path)) == dotted_types["steps"]

    def test_syringe_command_line_preserves_quotes_around_gamemd_exe(self):
        cmd = ra2_run.syringe_command_line(Path(r"C:\Games\Syringe.exe"))
        assert isinstance(cmd, str)
        assert '"gamemd.exe" -SPAWN -CD -SPEEDCONTROL -LOG' in cmd


def test_run_requires_game_flag_or_env_var(monkeypatch, capsys):
    monkeypatch.delenv("RA2_USE_GAME", raising=False)
    with pytest.raises(SystemExit) as error:
        ra2_run.main(["--plan", "dummy.json"])
    assert error.value.code == 2
    assert "--game or RA2_USE_GAME is required" in capsys.readouterr().err


def synthetic_yr(trailer="96fc6f5c", *, size=0x497110, timestamp=0x3BDF544E):
    """Inert zero-filled data with a DOS signature, PE header and fixed test CRC."""
    data = bytearray(size)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x80)
    struct.pack_into("<4sHHI", data, 0x80, b"PE\0\0", 0x14C, 1, timestamp)
    data[-4:] = bytes.fromhex(trailer)
    return data


class TestStagingSafety:
    @pytest.fixture(autouse=True)
    def setup_evidence(self, tmp_path, monkeypatch, processes):
        def window_owner(hwnd, output):
            output._obj.value = 77
            return hwnd == 4242

        monkeypatch.setattr(
            window, "_user32", SimpleNamespace(
                GetWindowThreadProcessId=window_owner,
                GetForegroundWindow=lambda: 0,
                SetThreadDpiAwarenessContext=lambda context: 0,
                GetWindowRect=lambda hwnd, rect: hwnd == 4242,
                IsWindowVisible=lambda hwnd: False,
                IsIconic=lambda hwnd: False,
            ),
        )
        self.root = tmp_path
        self.game = self.root / "Game"
        self.game.mkdir()
        self.exe_bytes = synthetic_yr()
        (self.game / "gamemd.exe").write_bytes(self.exe_bytes)
        (self.game / "spawnmap.ini").touch()
        (self.game / "Syringe.exe").write_bytes(b"MZ_FAKE_SYRINGE")
        (self.game / "spawn.ini").write_bytes(SAMPLE_SPAWN_INI)
        # Preserve the installed extension and its log.
        (self.game / "SampleExtension.dll").write_bytes(b"EXISTING_EXTENSION")
        (self.game / "SampleExtension").mkdir()
        (self.game / "SampleExtension" / "SampleExtension.log").write_bytes(b"existing log\r\n")

        self.dll = self.root / "RA2Use.dll"
        self.dll.write_bytes(b"MZ" + "COMMANDLINK_QA_RUN".encode("utf-16-le") + b".syhks00")
        self.run_dir = self.root / "run1"
        self.run_dir.mkdir()
        monkeypatch.setenv("RA2_USE_GAME", str(self.game))
        monkeypatch.delenv("RA2USE_RESTORE_HWND", raising=False)
        check_output = subprocess.check_output

        def process_output(command, **kwargs):
            if command[0] == "tasklist":
                return '"System","4","Services","0","24 K"'
            return check_output(command, **kwargs)

        monkeypatch.setattr(subprocess, "check_output", process_output)

    @pytest.mark.parametrize("value, status", [(b"Yes", 1), (b"1", 1), (b"false", 0)])
    def test_single_player_doctor_checks_spawner_mode(self, value, status, capsys):
        raw = SAMPLE_SPAWN_INI.replace(b"[Settings]", b"[Settings]\r\nForceMultiplayer=" + value)
        (self.game / "spawn.ini").write_bytes(raw)
        assert cli.main(["doctor", "--dll", str(self.dll)]) == status
        errors = json.loads(capsys.readouterr().out)["errors"]
        assert bool(errors) == bool(status)
        assert (self.game / "spawn.ini").read_bytes() == raw

    @pytest.mark.parametrize("trailer, crc32", [("96fc6f5c", "0x89B510CE"), ("2691b11a", "0x54CC0A13")])
    def test_doctor_checks_both_yr_variants_without_staging(self, trailer, crc32, capsys):
        (self.game / "gamemd.exe").write_bytes(synthetic_yr(trailer))
        assert cli.main(["doctor", "--dll", str(self.dll)]) == 0
        result = json.loads(capsys.readouterr().out)
        assert result["engine"] == {"size": 0x497110, "timestamp": "0x3BDF544E", "crc32": crc32}
        assert result["extensions"] == ["SampleExtension.dll"]
        assert result["spawn"]["ai_players"] == 1
        assert result["ddraw"]["present"] is False
        assert result["control_dll"] == str(self.dll)
        assert result["recorder"].endswith("recorder.exe")
        assert (self.game / "spawn.ini").read_bytes() == SAMPLE_SPAWN_INI
        assert not (self.game / "RA2Use.dll").exists()

    @pytest.mark.parametrize(
        "options, expected",
        [
            ({}, "987654"),
            ({"restore_focus": False}, None),
            ({"extra_env": {"RA2USE_RESTORE_HWND": "0"}}, "0"),
        ],
    )
    def test_restores_previous_foreground_unless_disabled(self, monkeypatch, options, expected):
        env = {}

        def stop_at_launch(*args, **kwargs):
            env.update(kwargs["env"])
            raise OSError("launcher unavailable")

        monkeypatch.setattr(window, "foreground_window", lambda: 987654)
        monkeypatch.setattr(subprocess, "Popen", stop_at_launch)
        with pytest.raises(OSError, match="launcher unavailable"):
            with ra2_run.live_session(game_dir=self.game, run_dir=self.run_dir, host_dll=self.dll, **options):
                pytest.fail("launch should have failed")
        assert env.get("RA2USE_RESTORE_HWND") == expected
        assert (self.game / "spawn.ini").read_bytes() == SAMPLE_SPAWN_INI
        assert not (self.game / "RA2Use.dll").exists()

    @pytest.mark.parametrize(
        "complete, exit_code, stalled, expected_status",
        [(True, 0, False, 0), (True, 99, False, 2), (False, 0, False, 1), (True, 0, True, 1)],
    )
    def test_session_status_and_restoration_via_game_env(
        self, monkeypatch, sample_media, processes, complete, exit_code, stalled, expected_status
    ):
        processes.stalled = stalled
        folder = self.run_dir

        popen = subprocess.Popen

        def fake_launch(command, **kwargs):
            if isinstance(command, list) and command[1] == "--verify":
                return popen(command, **kwargs)
            if "executable" in kwargs:
                (folder / "game.ready").write_text("4242 77", encoding="ascii")
                (folder / "events.log").write_text(
                    "native frame=10 ms=1000 qa play\n"
                    "native frame=20 ms=2000 qa action=end arg=- due=10 elapsed=10\n"
                    "native frame=20 ms=2000 qa finished result=complete\n"
                    "native frame=23 ms=2200 qa exit queued=1\n",
                    encoding="utf-8",
                )
                (self.game / "syringe.log").write_text(
                    f"[10:00:05] SyringeDebugger::Run: Done with exit code {exit_code}\n", encoding="utf-8"
                )
                if complete:
                    (folder / "result.txt").write_text("complete\n", encoding="ascii")
                    ra2_use.write_json(folder / "session.json", {"protocol": 1, "result": "complete"})
                return SimpleNamespace(pid=11, wait=lambda timeout: exit_code, poll=lambda: exit_code)
            (folder / "recording.ready").write_text("1000", encoding="ascii")
            shutil.copyfile(sample_media / "game.mp4", folder / "game.mp4")
            return SimpleNamespace(wait=lambda timeout: 0)

        monkeypatch.setattr(subprocess, "Popen", fake_launch)
        status = cli.main(
            ["run", "--dll", str(self.dll), "--out", str(folder), "--timeout", "1", "--session"]
        )
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        assert status == expected_status
        assert report["restored"] and (self.game / "spawn.ini").read_bytes() == SAMPLE_SPAWN_INI
        assert not (self.game / "RA2Use.dll").exists()
        assert report["scenario_passed"] is (complete and not stalled)
        assert report["passed"] is (expected_status == 0)
        assert (report["launcher_exit"], report["engine_exit"]) == (exit_code, str(exit_code))
        if stalled:
            assert report["forced_shutdown"] and not report["clean_exit"]
            assert processes.terminated == [301]
            assert any("forced" in error.lower() for error in report["errors"])
        elif complete:
            assert not report["errors"] and not processes.terminated
        else:
            assert any("result.txt" in error for error in report["errors"])

    def test_stages_settings_slices_log_and_restores_on_exception(self):
        orig_spawn_hash = sha256_bytes(SAMPLE_SPAWN_INI)
        original_extension_hash = sha256_bytes((self.game / "SampleExtension.dll").read_bytes())

        class Boom(RuntimeError):
            pass

        with pytest.raises(Boom):
            with ra2_run.StagedGame(
                game_dir=self.game,
                host_dll=self.dll,
                run_dir=self.run_dir,
                check_processes=False,
            ):
                # Inside staged block: RA2Use.dll exists, GameSpeed=4 & UnitCount=6 applied.
                assert (self.game / "RA2Use.dll").is_file()
                staged_ini = (self.game / "spawn.ini").read_text(encoding="utf-8")
                assert "GameSpeed=4" in staged_ini
                assert "UnitCount=6" in staged_ini
                # Simulate game writing RA2Use\RA2Use.log
                (self.game / "RA2Use").mkdir()
                (self.game / "RA2Use" / "RA2Use.log").write_bytes(
                    b"native frame=10 ms=1000 qa ready pid=123 actions=1\r\n"
                )
                raise Boom("simulated crash")

        # Restore the original config, leave the extension untouched and keep only new events.
        assert sha256_bytes((self.game / "spawn.ini").read_bytes()) == orig_spawn_hash
        assert not (self.game / "RA2Use.dll").exists()
        assert not (self.game / "RA2Use").exists()
        assert sha256_bytes((self.game / "SampleExtension.dll").read_bytes()) == original_extension_hash
        assert (self.game / "SampleExtension" / "SampleExtension.log").is_file()
        assert "qa ready pid=123" in (self.run_dir / "events.log").read_text(encoding="utf-8")

    def test_refuses_network_spawn_ini_or_unmarked_dll(self):
        (self.game / "spawn.ini").write_bytes(SAMPLE_SPAWN_INI + b"\r\n[Tunnel]\r\nIp=1.2.3.4\r\n")
        with pytest.raises(ValueError):
            with ra2_run.StagedGame(
                game_dir=self.game,
                host_dll=self.dll,
                run_dir=self.run_dir,
                check_processes=False,
            ):
                pass

        (self.game / "spawn.ini").write_bytes(SAMPLE_SPAWN_INI)
        unmarked = self.root / "Unmarked.dll"
        unmarked.write_bytes(b"MZ_NO_MARKER")
        with pytest.raises(ValueError):
            with ra2_run.StagedGame(
                game_dir=self.game,
                host_dll=unmarked,
                run_dir=self.run_dir,
                check_processes=False,
            ):
                pass

    @pytest.mark.parametrize(
        "trailer, changes, reason",
        [
            ("2069c4d5", {"timestamp": 0}, "timestamp"),
            ("fe71f5f4", {"size": 0x497111}, "size"),
            ("00000000", {}, "crc32"),
            (None, {}, "gamemd-spawn.exe"),
        ],
    )
    @pytest.mark.parametrize("command", ["doctor", "run"])
    def test_nonstandard_engine_refused_before_staging(self, trailer, changes, reason, command, capsys):
        exe = self.game / "gamemd.exe"
        if trailer:
            exe.write_bytes(synthetic_yr(trailer, **changes))
        else:
            exe.rename(self.game / "gamemd-spawn.exe")
        args = ["--session", "--out", str(self.run_dir)] if command == "run" else []
        assert cli.main([command, "--dll", str(self.dll), *args]) != 0
        out = capsys.readouterr()
        message = (out.out + out.err).lower()
        assert reason in message and "gamemd.exe" in message and "syringe.exe" in message
        assert not (self.game / "RA2Use.dll").exists()
        assert (self.game / "spawn.ini").read_bytes() == SAMPLE_SPAWN_INI

    def test_doctor_reports_all_missing_prerequisites_at_once(self, capsys):
        (self.game / "Syringe.exe").unlink()
        (self.game / "spawnmap.ini").unlink()
        self.dll.write_bytes(b"unmarked")
        (self.game / "RA2Use.dll").write_bytes(b"already present")
        assert cli.main(["doctor", "--dll", str(self.dll)]) != 0
        result = json.loads(capsys.readouterr().out)
        errors = "\n".join(result["errors"])
        for issue in ("Syringe.exe", "spawnmap.ini", "COMMANDLINK_QA_RUN", "already exists"):
            assert issue in errors
        assert (self.game / "RA2Use.dll").read_bytes() == b"already present"

    @pytest.mark.parametrize(
        "spawn, allowed",
        [
            (SAMPLE_SPAWN_INI.replace(b"AIPlayers=1", b"AIPlayers=0"), True),
            (SAMPLE_SPAWN_INI.replace(b"AIPlayers=1", b"AIPlayers=7"), True),
            (SAMPLE_SPAWN_INI.replace(b"AIPlayers=1", b"AIPlayers=8"), False),
            (SAMPLE_SPAWN_INI.replace(b"PlayerCount=1", b"PlayerCount=2"), False),
            (SAMPLE_SPAWN_INI.replace(b"PlayerCount=1", b"PlayerCount=2\r\nPlayerCount=1"), False),
            (SAMPLE_SPAWN_INI.replace(b"IsSpectator=False", b"IsSpectator=True"), False),
            (SAMPLE_SPAWN_INI + b"[Tunnel] ; LAN\r\n", False),
            (SAMPLE_SPAWN_INI + b"[Other1]\r\n", False),
            (SAMPLE_SPAWN_INI + b"  Ip =1.2.3.4\r\n", False),
            (SAMPLE_SPAWN_INI + b"TunnelPort=54000\r\n", False),
            (SAMPLE_SPAWN_INI + b"IsHost=True\r\n", False),
        ],
    )
    def test_doctor_accepts_only_unambiguous_single_player_skirmishes(self, spawn, allowed):
        (self.game / "spawn.ini").write_bytes(spawn)
        assert (cli.main(["doctor", "--dll", str(self.dll)]) == 0) is allowed
        assert (self.game / "spawn.ini").read_bytes() == spawn

    @pytest.mark.parametrize("icon, trailer", [(True, "96fc6f5c"), (False, "2691b11a")])
    def test_run_uses_only_present_resources_and_overrides(self, icon, trailer, monkeypatch):
        original = SAMPLE_SPAWN_INI.replace(b"AIPlayers=1", b"AIPlayers=0")
        (self.game / "spawn.ini").write_bytes(original)
        (self.game / "gamemd.exe").write_bytes(synthetic_yr(trailer))
        if icon:
            (self.game / "Resources").mkdir()
            (self.game / "Resources" / "clienticon.ico").touch()
        observed = {}

        def interrupt(command, **kwargs):
            observed["command"] = command
            observed["spawn"] = (self.game / "spawn.ini").read_bytes()
            raise OSError("synthetic interruption")

        monkeypatch.setattr(subprocess, "Popen", interrupt)
        assert (
            cli.main(
                [
                    "run",
                    "--session",
                    "--dll",
                    str(self.dll),
                    "--out",
                    str(self.run_dir),
                    "--game-speed",
                    "3",
                    "--unit-count",
                    "2",
                    "--launch-arg=-b=48",
                    "--launch-arg=two words",
                ]
            )
            != 0
        )
        expected = f'"{self.game / "Syringe.exe"}" "gamemd.exe" -SPAWN -CD -SPEEDCONTROL -LOG'
        if icon:
            expected += " -icon Resources/clienticon.ico"
        assert observed["command"] == expected + ' -b=48 "two words"'
        assert b"GameSpeed=3\r\n" in observed["spawn"]
        assert b"UnitCount=2\r\n" in observed["spawn"]
        assert (self.game / "spawn.ini").read_bytes() == original

    @pytest.mark.parametrize(
        "original, patch",
        [
            (b"[ddraw]\r\nwindowed=false\r\nfullscreen=true\r\nwidth=1920\r\nheight=1080\r\n", True),
            (b"[ddraw]\nWINDOWED=TRUE\nwidth=0\nheight=bad\n", True),
            (b"[ddraw]\nwindowed=true\nwidth=1024\nheight=768\nborder=false\n", False),
            (b"; generated on first launch\n", True),
            (None, False),
        ],
    )
    def test_window_settings_restored_even_if_renderer_rewrites_them(
        self, original, patch, monkeypatch, capsys
    ):
        renderer = self.game / "ddraw.ini"
        if original is not None:
            original = b"\xef\xbb\xbf[other]\r\nwidth=42\r\n" + original
            renderer.write_bytes(original)
        assert cli.main(["doctor", "--dll", str(self.dll)]) == 0
        assert json.loads(capsys.readouterr().out)["ddraw"]["will_stage"] is patch
        at_launch = []

        def interrupted_start(command, **kwargs):
            at_launch.append(renderer.read_bytes() if renderer.is_file() else None)
            renderer.write_bytes(b"[ddraw]\nwidth=9\nheight=9\n")
            raise OSError("synthetic interruption")

        monkeypatch.setattr(subprocess, "Popen", interrupted_start)
        assert cli.main(["run", "--session", "--dll", str(self.dll), "--out", str(self.run_dir)]) != 0
        if patch:
            staged = at_launch[0].lower().splitlines()
            assert b"width=42" in staged and b"fullscreen=true" not in staged
            for entry in (b"[ddraw]", b"windowed=true", b"border=true", b"width=1280", b"height=720"):
                assert entry in staged
        else:
            assert at_launch == [original]
        stage = json.loads((self.run_dir / "stage.json").read_text(encoding="utf-8"))
        if original is None:
            assert not renderer.exists()
        else:
            assert (self.run_dir / "ddraw.ini.backup").read_bytes() == original
            assert stage["original_ddraw_sha256"] == sha256_bytes(original)
            assert renderer.read_bytes() == original
        assert (self.game / "spawn.ini").read_bytes() == SAMPLE_SPAWN_INI

    def test_startup_crash_copies_only_new_snapshot_diagnostics(self, monkeypatch):
        old = self.game / "debug/snapshot-20260101-110000/except.txt"
        old.parent.mkdir(parents=True)
        old.write_bytes(b"historical")
        new = self.game / "debug/snapshot-20260102-120000/except.txt"

        def crash(command, **kwargs):
            new.parent.mkdir()
            new.write_bytes(b"Exception code: C000001D")
            new.with_name("debug.log").write_bytes(b"boot")
            raise OSError("startup crash")

        monkeypatch.setattr(subprocess, "Popen", crash)
        assert cli.main(["run", "--session", "--dll", str(self.dll), "--out", str(self.run_dir)]) == 1
        assert (self.run_dir / "except.txt").read_bytes() == b"Exception code: C000001D"
        assert (self.run_dir / "debug.log").read_bytes() == b"boot"
        assert old.read_bytes() == b"historical"
        assert new.read_bytes() == b"Exception code: C000001D"

    @pytest.mark.parametrize("write_logs", [True, False])
    def test_only_new_logs_collected_and_all_earlier_files_survive(self, monkeypatch, write_logs):
        paths = {
            "events.log": self.game / "RA2Use" / "RA2Use.log",
            "Syringe.log": self.game / "syringe.log",
            "except.txt": self.game / "except.txt",
            "debug.log": self.game / "Debug" / "debug.log",
        }
        for path in paths.values():
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"previous run\r\n")
        (self.game / "RA2Use" / "unrelated.bin").write_bytes(b"other")
        (self.game / "RA2Use-notes.txt").write_text("keep")
        before = {str(path): path.read_bytes() for path in self.game.rglob("*") if path.is_file()}

        def interrupted_start(command, **kwargs):
            if write_logs:
                for name, path in paths.items():
                    with path.open("ab") as f:
                        f.write(f"new {name}\r\n".encode())
            raise OSError("synthetic interruption")

        monkeypatch.setattr(subprocess, "Popen", interrupted_start)
        assert cli.main(["run", "--session", "--dll", str(self.dll), "--out", str(self.run_dir)]) != 0
        after = {str(path): path.read_bytes() for path in self.game.rglob("*") if path.is_file()}
        assert after == before
        for name in paths:
            log = self.run_dir / name
            if write_logs:
                assert log.read_bytes() == f"new {name}\r\n".encode()
            else:
                assert not log.exists() or not log.read_bytes()

    @pytest.mark.parametrize("mode", ["--plan", "--session"])
    def test_refuses_to_reuse_evidence(self, mode, monkeypatch):
        (self.run_dir / "game.ready").write_bytes(b"123 456")
        (self.run_dir / "report.json").write_bytes(b"old Evidence")
        plan = self.root / "scenario.json"
        plan.write_text('{"steps":[[0,"end"]]}')
        args = ["--plan", str(plan)] if mode == "--plan" else ["--session"]

        def refuse_start(*args, **kwargs):
            pytest.fail("stale game.ready must be refused before launch")

        monkeypatch.setattr(subprocess, "Popen", refuse_start)
        assert cli.main(["run", *args, "--dll", str(self.dll), "--out", str(self.run_dir)]) != 0
        assert (self.run_dir / "report.json").read_bytes() == b"old Evidence"
        assert sorted(p.name for p in self.run_dir.iterdir()) == ["game.ready", "report.json"]

    @pytest.mark.parametrize("mode", ["--plan", "--session"])
    def test_crash_before_game_ready_still_produces_an_exit_assessment(self, mode, monkeypatch):
        plan = self.root / "scenario.json"
        plan.write_text('{"steps":[[0,"end"]]}')
        args = ["--plan", str(plan)] if mode == "--plan" else ["--session"]
        popen = subprocess.Popen

        def failed_start(command, **kwargs):
            return popen(
                [
                    sys.executable,
                    "-c",
                    """
from pathlib import Path
Path('Syringe.log').write_text('[12:00:23] SyringeDebugger::Run: Done with exit code C0000005')
Path('except.txt').write_text('Exception code: C0000005')
Path('RA2Use').mkdir()
Path('RA2Use/RA2Use.log').write_text('native frame=11 ms=1000 qa ready')
raise SystemExit(99)
""",
                ],
                cwd=kwargs["cwd"],
                env=kwargs["env"],
            )

        monkeypatch.setattr(subprocess, "Popen", failed_start)
        assert cli.main(["run", *args, "--dll", str(self.dll), "--out", str(self.run_dir)]) != 0
        report = json.loads((self.run_dir / "report.json").read_text(encoding="utf-8"))
        assert report["engine_exit"] == "C0000005" and report["launcher_exit"] == 99
        assert report["restored"] and not report["passed"] and not report["known_exit_issue"]
        assert any("game.ready" in entry for entry in report["errors"])
        assert (self.run_dir / "index.html").exists()
        assert (self.run_dir / "except.txt").read_text() == "Exception code: C0000005"
        assert not (self.game / "RA2Use").exists()
        assert not (self.game / "RA2Use.dll").exists()

    def test_in_match_crash_keeps_exit_details_despite_incomplete_recording(self, monkeypatch):
        folder = self.run_dir
        popen = subprocess.Popen

        def fake_game(command, **kwargs):
            if "executable" in kwargs:
                (folder / "game.ready").write_text("4242 77")
                (folder / "session.jsonl").write_bytes(b'{"status":"ok","verb":')
                (self.game / "Syringe.log").write_text("SyringeDebugger::Run: Done with exit code C0000005")
                (self.game / "Debug").mkdir()
                (self.game / "Debug" / "except.txt").write_text("Exception code: C0000005")
                return SimpleNamespace(pid=11, wait=lambda timeout: 99, poll=lambda: 99)
            if command[1] == "--verify":
                return popen(command, **kwargs)
            (folder / "recording.ready").write_text("1000")
            (folder / "game.mp4").write_bytes(b"truncated")
            return SimpleNamespace(wait=lambda timeout: 1)

        monkeypatch.setattr(subprocess, "Popen", fake_game)
        assert (
            cli.main(["run", "--session", "--dll", str(self.dll), "--out", str(folder), "--timeout", "1"])
            != 0
        )
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        assert report["restored"] and not report["passed"] and not report["known_exit_issue"]
        assert report["engine_exit"] == "C0000005" and report["launcher_exit"] == 99
        assert report["decoded_frames"] == 0 and report["errors"]
        assert not any("timed out" in msg.lower() for msg in report["errors"])
        assert (folder / "except.txt").read_text() == "Exception code: C0000005"
        assert not (self.game / "Debug").exists()

    def test_slow_game_start_uses_the_cli_timeout(self, monkeypatch):
        folder = self.run_dir
        clock = SimpleNamespace(now=0)

        def elapse(seconds):
            clock.now += seconds
            if clock.now >= 65 and not (folder / "game.ready").exists():
                (folder / "game.ready").write_text("4242 77")

        def slow_game(command, **kwargs):
            if "executable" not in kwargs:
                (folder / "recording.ready").write_text("1000")
                (folder / "result.txt").write_text("complete")
            return SimpleNamespace(pid=11, poll=lambda: None, wait=lambda timeout: 0, kill=lambda: None)

        monkeypatch.setattr(ra2_run, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=elapse))
        monkeypatch.setattr(subprocess, "Popen", slow_game)
        # This fixture has no video. The handshake must still complete and restore the game.
        cli.main(["run", "--session", "--dll", str(self.dll), "--out", str(folder), "--timeout", "90"])
        assert (folder / "play.flag").exists() and (folder / "stop.flag").exists()
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        assert report["restored"] and report["result"] == "complete"

    def test_timeout_and_failed_recording_stop_do_not_skip_launcher_cleanup(self, monkeypatch):
        folder = self.run_dir
        launcher = SimpleNamespace(pid=11, code=None)
        recorder = SimpleNamespace(code=None)
        for child in (launcher, recorder):
            child.kill = lambda p=child: setattr(p, "code", 1)
            child.poll = lambda p=child: p.code

            def wait(timeout, p=child):
                if p.code is None:
                    raise subprocess.TimeoutExpired("synthetic", timeout)
                return p.code

            child.wait = wait

        def stalled_game(command, **kwargs):
            if "executable" in kwargs:
                (folder / "game.ready").write_text("4242 77")
                return launcher
            (folder / "recording.ready").write_text("1000")
            return recorder

        touch = Path.touch

        def fail_stop(path, *args, **kwargs):
            if path.name == "recording.stop":
                raise OSError("synthetic disk failure")
            return touch(path, *args, **kwargs)

        monkeypatch.setattr(Path, "touch", fail_stop)
        monkeypatch.setattr(subprocess, "Popen", stalled_game)
        assert (
            cli.main(["run", "--session", "--dll", str(self.dll), "--out", str(folder), "--timeout", "1"])
            != 0
        )
        assert launcher.poll() == recorder.poll() == 1
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        assert report["launcher_exit"] == 1 and report["restored"] and not report["passed"]
        assert any("timed out" in e.lower() for e in report["errors"])
        assert any("recording.stop" in e for e in report["errors"])
        assert (self.game / "spawn.ini").read_bytes() == SAMPLE_SPAWN_INI
        assert not (self.game / "RA2Use.dll").exists()

    def test_keyboard_interrupt_while_staging_restores_each_original_and_reports(self, monkeypatch):
        original = b"[ddraw]\nwindowed=false\n"
        (self.game / "ddraw.ini").write_bytes(original)
        (self.game / "Syringe.log").write_bytes(b"historical")
        rename = Path.rename

        def interrupt(path, target):
            result = rename(path, target)
            if path == self.game / "ddraw.ini":
                raise KeyboardInterrupt
            return result

        monkeypatch.setattr(Path, "rename", interrupt)
        assert cli.main(["run", "--session", "--dll", str(self.dll), "--out", str(self.run_dir)]) == 130
        report = json.loads((self.run_dir / "report.json").read_text(encoding="utf-8"))
        assert report["restored"] and not report["passed"]
        assert report["engine_exit"] == "unknown" and report["launcher_exit"] is None
        assert not (self.game / "RA2Use.dll").exists() and not list(self.game.glob("*.bak"))
        assert (self.game / "ddraw.ini").read_bytes() == original
        assert (self.game / "spawn.ini").read_bytes() == SAMPLE_SPAWN_INI
        assert (self.game / "Syringe.log").read_bytes() == b"historical"
        assert not (self.run_dir / "Syringe.log").exists()

    def test_plan_handshake_and_offline_verification_with_a_fake_game_loop(
        self, monkeypatch, sample_media, processes
    ):
        folder = self.run_dir
        plan = self.root / "plan.json"
        plan.write_text('{"steps":[[10,"end"]]}')
        popen = subprocess.Popen

        def fake_process(command, **kwargs):
            if "executable" in kwargs:
                launcher = popen(
                    [
                        sys.executable,
                        "-c",
                        """
import os, time
from pathlib import Path
folder = Path(os.environ['COMMANDLINK_QA_RUN'])
def wait_for(name):
    for _ in range(500):
        if (folder / name).exists():
            return
        time.sleep(.02)
    raise TimeoutError(name)

assert (folder / 'plan.txt').read_text().strip() == '10 end - 0 0'
(folder / 'game.ready').write_text('4242 77')
wait_for('play.flag')
Path('RA2Use').mkdir()
Path('RA2Use/RA2Use.log').write_text('native frame=20 ms=2000 qa action=end arg=- due=10 elapsed=10\\n')
(folder / 'result.txt').write_text('complete')
wait_for('stop.flag')
Path('Syringe.log').write_text('[12:00:23] SyringeDebugger::Run: Done with exit code 0')
""",
                    ],
                    cwd=kwargs["cwd"],
                    env=kwargs["env"],
                )
                processes.parent = launcher.pid
                return launcher
            if command[1] == "--verify":
                return popen(command, **kwargs)
            (folder / "recording.ready").write_text("1000")
            shutil.copyfile(sample_media / "game.mp4", folder / "game.mp4")
            return SimpleNamespace(wait=lambda timeout: 0)

        monkeypatch.setattr(subprocess, "Popen", fake_process)
        assert cli.main(["run", "--plan", str(plan), "--out", str(folder), "--dll", str(self.dll)]) == 0
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        assert report["restored"] and report["passed"] and report["decoded_frames"] == 24
        assert report["launcher_exit"] == 0 and report["engine_exit"] == "0"
        assert cli.main(["verify", str(folder)]) == 0
