"""Portable synthetic regression suite for RA2-use.

Covers the two agreed seams without a game, game DLL, or real Evidence:
1. Plan 5-token tamper detection across all Action kinds and single KEYS table.
2. Pre-built binary discovery (failing loudly instead of silently passing 0 tests as green).
3. Full offline Verification (with synthetic H.264 video from `recorder.exe --self-test`)
   with at least one passing case and one must-fail case for every Action kind in the
   executor's table, the live Session -> export_plan -> replay path, periodic broadcast,
   and the two required CLI negative cases (1-pixel click change -> exit 2, wrong volley
   participant -> exit 1).
4. Exit assessment (`assess_exit`, `confirmed_exit`, `expected_exceptions`) and legacy
   `render_report` reassessment on synthetic `debug.log` and `Syringe.log`.
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from ra2_use import cli
from ra2_use import evidence as ra2_use
from ra2_use import run as ra2_run
from ra2_use import session as ra2_session
from tests import support

ROOT = Path(__file__).resolve().parent.parent

# The fake --rts Session accepts these same Actions after a select-id.
RTS_PLAN = [
    ("140 camera - 110 111", [140, "camera", 110, 111]),
    ("150 camera 11 0 0", [150, "camera", "11"]),
    ("160 stop - 0 0", [160, "stop"]),
    ("170 guard - 0 0", [170, "guard"]),
    ("180 scatter - 0 0", [180, "scatter"]),
    ("190 attack-move - 45 52", [190, "attack-move", 45, 52]),
    ("200 group-set - 9 0", [200, "group-set", 9]),
    ("210 group-select - 9 0", [210, "group-select", 9]),
    ("220 primary 18 0 0", [220, "primary", "18"]),
    ("230 repair 18 0 0", [230, "repair", "18"]),
    ("240 toggle-power 18 0 0", [240, "toggle-power", "18"]),
    ("250 sell 18 0 0", [250, "sell", "18"]),
    ("260 suspend mtnk 0 0", [260, "suspend", "mtnk"]),
    ("270 abandon MTNK 0 0", [270, "abandon", "MTNK"]),
    ("280 fire-sw NukeSpecial 60 70", [280, "fire-sw", "NukeSpecial", 60, 70]),
]

# Canonical valid Plan lines covering all Action kinds in the executor's table.
CANONICAL_PLAN = [
    ("0 select AMCV 0 0", [0, "select", "AMCV"]),
    ("10 key F9 120 0", [10, "key", "F9"]),
    ("20 move - 300 400", [20, "move", 300, 400]),
    ("30 click - 123 534", [30, "click", 123, 534]),
    ("40 hover AMCV 0 -1", [40, "hover", "AMCV", 0, -1]),
    ("50 map AMCV 1 0", [50, "map", "AMCV", 1, 0]),
    ("60 dump after_map 0 0", [60, "dump", "after_map"]),
    ("70 select-id 11 0 0", [70, "select-id", "11"]),
    ("80 select-add 12,13 0 0", [80, "select-add", "12,13"]),
    ("85 deploy - 0 0", [85, "deploy"]),
    ("90 move-to - 45 52", [90, "move-to", 45, 52]),
    ("100 attack-id 77 0 0", [100, "attack-id", "77"]),
    ("110 produce E1 0 0", [110, "produce", "E1"]),
    ("120 place GAPOWR 46 53", [120, "place", "GAPOWR", 46, 53]),
    ("130 state after_place 0 0", [130, "state", "after_place"]),
    *RTS_PLAN,
    ("300 end - 0 0", [300, "end"]),
]

VOLLEY_LINES = [
    "native frame=305 ms=503630 cast type=AMCV id=11 cost=0 hp=100->100 controller=0",
    "native frame=305 ms=503630 fire caster=11 from=60,70 weapon=Salvo bullet=901 to=65,70 target=0",
    "native frame=305 ms=503630 cast type=E1 id=12 cost=0 hp=100->100 controller=11",
    "native frame=305 ms=503630 fire caster=12 from=61,70 weapon=Salvo bullet=902 to=65,70 target=0",
]

BROADCAST_LINES = [
    # Controller 11 at (60,70); source 12 at (62,70) dist^2=4 (inside 1..25); source 19 at (70,70) dist^2=100 (outside).
    # Sampled every 15 frames from 0 up to the firing frame 30 (frames 0, 15, 30).
    *(
        f"native frame={f} ms={500000 + f * 66} qa radio source={src} from={sx},70 "
        f"receiver=11 at=60,70 minimum=1 maximum=5 rate=15 in_range={hit}"
        for f in (0, 15, 30)
        for src, sx, hit in ((12, 62, 1), (19, 70, 0))
    ),
    "native frame=30 ms=501980 cast type=AMCV id=11 cost=0 hp=100->100 controller=0",
    "native frame=30 ms=501980 fire caster=11 from=60,70 weapon=Salvo bullet=901 to=65,70 target=0",
    "native frame=30 ms=501980 cast type=E1 id=12 cost=0 hp=100->100 controller=11",
    "native frame=30 ms=501980 fire caster=12 from=62,70 weapon=Salvo bullet=902 to=65,70 target=0",
]


class TestPlanTamperCoverage:
    @pytest.fixture(autouse=True)
    def setup_evidence(self, tmp_path):
        self.folder = tmp_path
        self.plan_lines = [line for line, _ in CANONICAL_PLAN]
        self.steps = [step for _, step in CANONICAL_PLAN]
        self.spec = {"steps": self.steps, "checks": []}

    def write_plan(self, lines):
        (self.folder / "plan.txt").write_text("\n".join(lines) + "\n", encoding="ascii")

    def test_named_key_codes_round_trip(self):
        self.write_plan(["0 key F9 120 0", "1 key ESC 27 0", "2 key A 65 0", "3 end - 0 0"])
        assert list(ra2_use.recorded_steps(self.folder)) == [
            [0, "key", "F9"], [1, "key", "ESC"], [2, "key", "A"], [3, "end"]
        ]

    def test_canonical_plan_compiles_and_reads_back_unchanged(self):
        assert ra2_run.compile_plan(self.spec).splitlines() == self.plan_lines
        self.write_plan(self.plan_lines)
        assert list(ra2_use.recorded_steps(self.folder)) == self.steps

    @pytest.mark.parametrize("action", [
        ["camera", "11", 0, 0], ["camera", "11,12"], ["camera", "-"], ["camera", 33, 512],
        ["stop", 0], ["guard", "11"], ["scatter", 1, 0], ["attack-move", -1, 50],
        ["group-set", 10], ["group-select", -1], ["group-set", 2, 0], ["group-select", True],
        ["sell", "1\N{FULLWIDTH DIGIT ZERO}"], ["repair", "018"], ["toggle-power", "11,18"], ["primary", "2147483648"],
        ["suspend", "-"], ["abandon", "BAD!"], ["fire-sw", "-", 60, 70], ["fire-sw", "EMP", 512, 0],
    ])
    def test_rejects_unrepresentable_or_out_of_bounds_orders(self, action):
        with pytest.raises(ValueError):
            ra2_run.compile_plan({"steps": [[0, *action], [1, "end"]]})

    def test_tampering_any_of_the_five_tokens_of_any_verb_fails_verify(self, capsys):
        ra2_use.write_json(self.folder / "scenario.json", self.spec)
        alt_tokens = [
            lambda tok: "00" if tok == "0" else f"{int(tok) + 1}",
            lambda tok: "click" if tok != "click" else "move",
            lambda tok: "19" if tok.isdigit() else "TAMPER",
            lambda tok: "8" if tok == "9" else f"{int(tok) + 1}",
            lambda tok: f"{int(tok) + 1}",
        ]
        for row_idx, (line, _) in enumerate(CANONICAL_PLAN):
            parts = line.split()
            assert len(parts) == 5
            for col_idx, mutate in enumerate(alt_tokens):
                tampered_parts = list(parts)
                tampered_parts[col_idx] = mutate(parts[col_idx])
                tampered_line = " ".join(tampered_parts)
                lines = list(self.plan_lines)
                lines[row_idx] = tampered_line
                self.write_plan(lines)
                with pytest.raises(ValueError):
                    ra2_use.verify(self.folder, self.spec)
                with pytest.raises(SystemExit) as rejected:
                    cli.main(["verify", str(self.folder)])
                assert rejected.value.code == 2, tampered_line
                assert "Recorded" in capsys.readouterr().err, tampered_line

    def test_non_canonical_integers_and_empty_labels_fail_recorded_steps(self):
        bad_lines = [
            (0, "0 select - 0 0"),
            (0, "0 select AMCV +0 0"),
            (1, "10 key F9 0120 0"),
            (1, "10 key UNKNOWN 120 0"),
            (3, "30 click - +123 534"),
            (4, "40 hover - 0 -1"),
            (4, "40 hover AMCV -0 -1"),
            (5, "50 map - 1 0"),
            (6, "60 dump - 0 0"),
            (9, "85 deploy AMCV 0 0"),
            (9, "85 deploy - 1 0"),
            (15, "140 teleport - 0 0"),
        ]
        for row_idx, bad_line in bad_lines:
            lines = list(self.plan_lines)
            lines[row_idx] = bad_line
            self.write_plan(lines)
            with pytest.raises(ValueError):
                list(ra2_use.recorded_steps(self.folder))

    def test_session_plan_form_agrees_on_unused_and_required_arguments(self):
        for record in [
            dict(verb="select", arg="-", x=0, y=0),
            dict(verb="dump", arg="-", x=0, y=0),
            dict(verb="hover", arg="-", x=0, y=0),
            dict(verb="map", arg="-", x=1, y=0),
            dict(verb="camera", arg="11", x=1, y=0),
            dict(verb="camera", arg="-", x=1, y=512),
            dict(verb="group-set", arg="-", x=10, y=0),
            dict(verb="group-select", arg="-", x=9, y=1),
            dict(verb="fire-sw", arg="-", x=1, y=2),
            dict(verb="teleport", arg="-", x=0, y=0),
        ]:
            (self.folder / "session.jsonl").write_text(
                json.dumps({**record, "status": "ok", "at": 0, "index": 1}), encoding="utf-8"
            )
            with pytest.raises(ValueError):
                ra2_session.export_plan(self.folder, self.folder / "invalid")


class TestPrebuiltBinaryDiscovery:
    def test_pytest_requires_prebuilt_binaries(self, tmp_path):
        missing = str(tmp_path / "missing.exe")
        for target, overrides in [
            ("tests/test_executor_evidence.py", {"RA2_USE_EXECUTOR_CHECKS": missing}),
            ("tests/test_session.py", {"RA2_USE_SESSION_GAME": missing}),
            ("tests/test_regression.py::TestSyntheticVideoVerification", {"RA2_USE_RECORDER": missing}),
        ]:
            env = {k: v for k, v in os.environ.items()
                   if k not in ("RA2_USE_EXECUTOR_CHECKS", "RA2_USE_SESSION_GAME", "RA2_USE_RECORDER")}
            env.update(overrides)
            proc = subprocess.run(
                [sys.executable, "-B", "-m", "pytest", "-x", "-q", target],
                cwd=ROOT, env=env, capture_output=True, encoding="utf-8", timeout=30,
            )
            assert proc.returncode != 0, proc.stdout + proc.stderr
            assert "cmake --build" in proc.stdout + proc.stderr

    def test_pytest_discovers_default_out_binaries_without_env_vars(self):
        env = {k: v for k, v in os.environ.items()
               if k not in ("RA2_USE_EXECUTOR_CHECKS", "RA2_USE_SESSION_GAME", "RA2_USE_RECORDER")}
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "pytest", "-x", "-q", "tests/test_executor_evidence.py"],
            cwd=ROOT, env=env, capture_output=True, encoding="utf-8", timeout=30,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert " skipped" not in proc.stdout + proc.stderr


class TestSyntheticVideoVerification:
    """End-to-end offline Verification against synthetic H.264 video from recorder.exe."""

    @pytest.fixture(autouse=True)
    def workspace(self, sample_media, tmp_path, request):
        self.checks_bin = support.executor_binary()
        self.game_bin = support.session_binary()
        self.sample_mp4 = sample_media / "game.mp4"
        self.sample_png = sample_media / "preview.png"
        self.root = tmp_path
        self.request = request

    def make_dir(self):
        return Path(tempfile.mkdtemp(dir=self.root))

    def build_evidence(self, plan_lines, *, checks=(), single_volley=False, broadcast=None, extra_events=()):
        folder = self.make_dir()
        (folder / "plan.txt").write_text("\n".join(plan_lines) + "\n", encoding="ascii")
        steps = list(ra2_use.recorded_steps(folder))
        spec = {"steps": steps, "checks": list(checks)}
        if single_volley:
            spec["single_volley"] = True
        if broadcast is not None:
            spec["broadcast"] = broadcast
        ra2_use.write_json(folder / "scenario.json", spec)

        replay = subprocess.run([self.checks_bin, "--replay", str(folder / "plan.txt")],
                                capture_output=True, timeout=60)
        assert replay.returncode == 0, replay.stderr.decode("utf-8", errors="replace")
        lines = replay.stdout.decode("utf-8").splitlines()
        if extra_events:
            end_idx = next(i for i, line in enumerate(lines) if " qa finished " in line)
            lines = lines[:end_idx] + list(extra_events) + lines[end_idx:]
        self.write_events(folder, lines)
        self.attach_media(folder, steps)
        return folder, spec, lines

    def attach_media(self, folder, steps, *, decoded_frames=24):
        shutil.copyfile(self.sample_mp4, folder / "game.mp4")
        dumps = [s[2] for s in steps if s[1] == "dump"]
        for label in dumps:
            shutil.copyfile(self.sample_png, folder / f"step-{label}.png")
        (folder / "result.txt").write_bytes(b"complete\r\n")
        ra2_use.write_json(folder / "report.json", {
            "decoded_frames": decoded_frames,
            "engine_exit": "0",
            "launcher_exit": 0,
        })
        ra2_use.write_json(folder / "capture.json", {
            "version": 1,
            "samples": 24,
            "fresh": 24,
            "duration_ms": 1916,
            "longest_gap_ms": 84,
            "longest_gap_at_ms": 0,
            "screenshots": [{"label": label, "age_ms": 0} for label in dumps],
        })

    @staticmethod
    def write_events(folder, lines):
        (folder / "events.log").write_bytes("".join(line + "\r\n" for line in lines).encode("utf-8"))

    @staticmethod
    def run_verify(folder, spec):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = ra2_use.verify(folder, spec)
        return code, json.loads(buf.getvalue())

    @staticmethod
    def run_cli_verify(folder):
        return subprocess.run(
            [sys.executable, "-B", "-m", "ra2_use", "verify", str(folder)],
            capture_output=True, encoding="utf-8", timeout=40,
        )

    def test_cli_verify_passes_and_rejects_one_pixel_click_wrong_volley_and_key_code_tamper(self):
        plan_lines = [line for line, _ in CANONICAL_PLAN]
        folder, _, lines = self.build_evidence(plan_lines, single_volley=True, extra_events=VOLLEY_LINES)

        ok = self.run_cli_verify(folder)
        assert ok.returncode == 0, ok.stderr
        shown = json.loads(ok.stdout)
        assert (shown["recheck_passed"], shown["frames"], shown["capture"]["live"]) == (True, 24, True)

        # Required negative case 1: 1-pixel change to saved click in plan.txt -> exit 2.
        original_plan = (folder / "plan.txt").read_text(encoding="ascii")
        assert "30 click - 123 534" in original_plan
        (folder / "plan.txt").write_text(
            original_plan.replace("30 click - 123 534", "30 click - 124 534"), encoding="ascii"
        )
        bad_pixel = self.run_cli_verify(folder)
        assert bad_pixel.returncode == 2, bad_pixel.stdout + bad_pixel.stderr
        assert "Recorded actions differ" in bad_pixel.stderr

        # Story 42 via CLI: key-code tamper in plan.txt (F9 120 -> 121) -> exit 2.
        (folder / "plan.txt").write_text(
            original_plan.replace("10 key F9 120 0", "10 key F9 121 0"), encoding="ascii"
        )
        bad_key = self.run_cli_verify(folder)
        assert bad_key.returncode == 2, bad_key.stdout + bad_key.stderr
        (folder / "plan.txt").write_text(original_plan, encoding="ascii")

        # Required negative case 2: wrong participant in a volley -> exit 1.
        wrong_volley = [line.replace("cast type=E1 id=12 ", "cast type=E1 id=13 ") for line in lines]
        assert wrong_volley != lines
        self.write_events(folder, wrong_volley)
        bad_volley = self.run_cli_verify(folder)
        assert bad_volley.returncode == 1, bad_volley.stderr
        volley_json = json.loads(bad_volley.stdout)
        assert not volley_json["recheck_passed"]
        failed_names = [c["name"] for c in volley_json["checks"] if not c["passed"]]
        assert failed_names == ["同一帧向同一格协同发射"]

    def test_every_action_kind_has_a_passing_and_must_fail_full_verification_with_synthetic_video(self):
        # (kind, plan_lines, trace_or_evidence_corruption)
        cases = [
            ("select", ["0 select AMCV 0 0", "5 end - 0 0"],
             lambda f, lines: self.write_events(f, [line.replace("arg=AMCV", "arg=E1") for line in lines])),
            ("key", ["0 key F9 120 0", "5 end - 0 0"],
             lambda f, lines: self.write_events(f, [line for line in lines if "qa action=key " not in line])),
            ("move", ["0 move - 300 400", "5 end - 0 0"],
             lambda f, lines: self.write_events(f, [line for line in lines if "qa action=move " not in line])),
            ("click", ["0 click - 123 534", "5 end - 0 0"],
             lambda f, lines: self.write_events(f, [line for line in lines if "qa action=click " not in line])),
            ("hover", ["0 hover AMCV 0 -1", "5 end - 0 0"],
             lambda f, lines: self.write_events(f, [line for line in lines if "qa action=hover " not in line])),
            ("map", ["0 map AMCV 1 0", "5 end - 0 0"],
             lambda f, lines: self.write_events(f, [line for line in lines if "qa action=map " not in line])),
            ("dump", ["0 dump shot_one 0 0", "5 end - 0 0"],
             lambda f, lines: (f / "step-shot_one.png").unlink()),
            ("end", ["0 key F9 120 0", "5 end - 0 0"],
             lambda f, lines: (f / "result.txt").write_bytes(b"cancel\r\n")),
            ("select-id", ["0 select-id 11 0 0", "5 end - 0 0"],
             lambda f, lines: self.write_events(
                 f, [line.replace("qa native=select-id units=11 result=accepted",
                               "qa native=select-id units=11 result=not-owned") for line in lines])),
            ("select-add", ["0 select-id 11 0 0", "5 select-add 12,13 0 0", "10 end - 0 0"],
             lambda f, lines: self.write_events(
                 f, [line.replace("qa native=select-add units=12,13 result=accepted",
                               "qa native=select-add units=12,13 result=unknown-id") for line in lines])),
            ("move-to", ["0 select-id 11 0 0", "5 move-to - 45 52", "10 end - 0 0"],
             lambda f, lines: self.write_events(
                 f, [line.replace("cell=45,52 result=accepted", "cell=45,52 result=no-selection") for line in lines])),
            ("attack-id", ["0 select-id 11 0 0", "5 attack-id 77 0 0", "10 end - 0 0"],
             lambda f, lines: self.write_events(
                 f, [line.replace("target=77 result=accepted", "target=77 result=not-visible") for line in lines])),
            ("produce", ["0 produce E1 0 0", "5 end - 0 0"],
             lambda f, lines: self.write_events(
                 f, [line.replace("type=E1 result=accepted", "type=E1 result=not-buildable") for line in lines])),
            ("place", ["0 place GAPOWR 46 53", "5 end - 0 0"],
             lambda f, lines: self.write_events(
                 f, [line.replace("type=GAPOWR cell=46,53 result=accepted",
                               "type=GAPOWR cell=46,53 result=not-ready") for line in lines])),
            ("deploy", ["0 select-id 11 0 0", "5 deploy - 0 0", "10 end - 0 0"],
             lambda f, lines: self.write_events(
                 f, [line.replace("qa native=deploy units=1 result=accepted",
                               "qa native=deploy units=1 result=refused") for line in lines])),
            ("state", ["0 state snap_one 0 0", "5 end - 0 0"],
             lambda f, lines: self.write_events(
                 f, [line.replace("owned=0 ", "owned=3 ") for line in lines])),
        ]

        def refused(verb):
            def corrupt(folder, lines):
                self.write_events(folder, [
                    line.replace("result=accepted", "result=refused") if f" qa native={verb} " in line else line
                    for line in lines
                ])
            return corrupt

        for line, step in RTS_PLAN:
            verb = step[1]
            plan = ["0 select-id 11 0 0"]
            if verb == "group-select":
                plan.append("5 group-set - 9 0")
            cases.append((verb, [*plan, line, "300 end - 0 0"], refused(verb)))
        assert {k for k, _, _ in cases} == set(ra2_use.PANEL) | set(ra2_use.NATIVE)

        for kind, plan_lines, break_evidence in cases:
            folder, spec, lines = self.build_evidence(plan_lines)
            code, shown = self.run_verify(folder, spec)
            assert (code, shown["recheck_passed"], shown["frames"]) == (0, True, 24), kind

            break_evidence(folder, lines)
            fail_code, fail_shown = self.run_verify(folder, spec)
            assert (fail_code, fail_shown["recheck_passed"]) == (1, False), kind

    def test_accepted_rts_order_must_match_the_saved_parameters(self):
        folder, spec, events = self.build_evidence([line for line, _ in CANONICAL_PLAN])
        for verb, before, after in [
            ("camera", "cell=110,111", "cell=110,112"), ("camera", "target=11", "target=12"),
            ("stop", "units=3", "units=0"), ("attack-move", "cell=45,52", "cell=46,52"),
            ("group-set", "group=9", "group=8"), ("group-select", "group=9", "group=0"),
            ("primary", "target=18", "target=11"), ("suspend", "type=mtnk", "type=E1"),
            ("fire-sw", "type=NukeSpecial", "type=EMP"), ("fire-sw", "cell=60,70", "cell=60,71"),
        ]:
            changed = [line.replace(before, after) if f" qa native={verb} " in line else line for line in events]
            self.write_events(folder, changed)
            failed = [c["name"] for c in ra2_use.evaluate(folder, spec) if not c["passed"]]
            assert failed == ["原生动作留痕"], (verb, before)

    def test_video_frame_count_mismatch_fails_verification(self):
        folder, spec, _ = self.build_evidence(["0 key F9 120 0", "5 end - 0 0"])
        ra2_use.write_json(folder / "report.json", {"decoded_frames": 25})
        code, shown = self.run_verify(folder, spec)
        assert (code, shown["recheck_passed"], shown["frames"]) == (1, False, 24)

    def test_periodic_broadcast_passes_and_fails_full_verification(self):
        folder, spec, lines = self.build_evidence(
            ["0 select AMCV 0 0", "10 key F9 120 0", "40 end - 0 0"],
            single_volley=True,
            broadcast={"min": 1, "max": 5, "rate": 15},
            extra_events=BROADCAST_LINES,
        )
        code, shown = self.run_verify(folder, spec)
        assert (code, shown["recheck_passed"]) == (0, True)

        # Corrupt distance eligibility (mark out-of-range source 19 as in_range=1 without firing).
        bad_lines = [line.replace("source=19 from=70,70 receiver=11 at=60,70 minimum=1 maximum=5 rate=15 in_range=0",
                               "source=19 from=70,70 receiver=11 at=60,70 minimum=1 maximum=5 rate=15 in_range=1")
                     for line in lines]
        self.write_events(folder, bad_lines)
        fail_code, fail_shown = self.run_verify(folder, spec)
        assert (fail_code, fail_shown["recheck_passed"]) == (1, False)
        assert "按地图距离复算接令名单" in [c["name"] for c in fail_shown["checks"] if not c["passed"]]

    def start_rts_game(self, folder):
        (folder / "play.flag").touch()
        game = subprocess.Popen([self.game_bin, "--game", str(folder), "--rts", "--seconds", "40"])
        self.request.addfinalizer(lambda: (game.kill() if game.poll() is None else None, game.wait(10)))
        self._wait_nonempty(folder / "game.ready")
        return game

    def test_cli_returns_each_rts_failure_once_and_keeps_the_session_open(self, capsys):
        folder = self.make_dir()
        ra2_session.request_session(folder)
        game = self.start_rts_game(folder)
        requests = [
            ("camera - 99 99", "not-visible"), ("camera 77", "not-owned"),
            ("stop", "no-selection"), ("guard", "no-selection"), ("scatter", "no-selection"),
            ("attack-move - 45 52", "no-selection"), ("group-set - 10", "bad-action"),
            ("group-select - 1", "refused"), ("sell 77", "not-owned"), ("repair 11", "refused"),
            ("toggle-power 999", "unknown-id"), ("primary 7", "refused"),
            ("suspend E1", "not-producing"), ("abandon Unknown", "not-buildable"),
            ("fire-sw NukeSpecial 99 99", "not-visible"),
        ]
        for index, (command, reason) in enumerate(requests):
            result = cli.main(["session", "--run", str(folder), "action", *command.split()])
            reply = json.loads(capsys.readouterr().out)
            assert (result, reply["status"], reply["reason"], reply["session"]) == (1, "failed", reason, "playing")
            assert (reply["index"], reply["at"]) == (index, reply["frame"] - 100)
        assert cli.main(["session", "--run", str(folder), "end"]) == 0
        ra2_session.leave_game(folder)
        assert game.wait(10) == 0
        assert len(ra2_session.records(folder)) == len(requests) + 1

    def test_session_export_and_replay_passes_and_fails_full_cli_verification_with_video(self):
        session_dir = self.make_dir() / "live_session"
        session_dir.mkdir()
        ra2_session.request_session(session_dir)
        game = self.start_rts_game(session_dir)

        with ra2_session.Session(session_dir) as s:
            for verb, arg, x, y in [
                ("select", "AMCV", 0, 0),
                ("key", "F9", 120, 0),
                ("move", "-", 300, 400),
                ("click", "-", 123, 534),
                ("hover", "AMCV", 0, 0),
                ("map", "AMCV", 1, 0),
                ("select-id", "11", 0, 0),
                ("select-add", "12", 0, 0),
                ("deploy", "-", 0, 0),
                ("move-to", "-", 45, 52),
                ("attack-id", "77", 0, 0),
                ("produce", "E1", 0, 0),
                ("place", "GAPOWR", 46, 53),
                ("state", "after_place", 0, 0),
            ]:
                reply = s.action(verb, arg, x, y)
                assert reply["status"] == "ok", reply
                s.wait(reply["frame"] + 2)
            expected_rts = []
            for line, step in RTS_PLAN:
                _, verb, arg, x, y = line.split()
                reply = s.action(verb, arg, int(x), int(y))
                assert (reply["status"], reply["reason"], reply["ran"]) == ("ok", "", True), reply
                assert reply["at"] == reply["frame"] - 100  # fake game starts at frame 100
                expected_rts.append([reply["at"], *step[1:]])
            shot = s.screenshot("session_shot")
            assert shot["status"] == "ok"
            s.wait(shot["frame"] + 2)
            assert s.end()["status"] == "ok"
        ra2_session.leave_game(session_dir)
        assert game.wait(10) == 0

        replay_dir = self.make_dir() / "exported_plan"
        exported = subprocess.run(
            [sys.executable, "-m", "ra2_use", "session", "--run", session_dir, "export", replay_dir],
            capture_output=True, encoding="utf-8", timeout=10,
        )
        assert exported.returncode == 0, exported.stderr
        steps = json.loads(exported.stdout)
        rts_verbs = {step[1] for step in expected_rts}
        assert [step for step in steps if step[1] in rts_verbs] == expected_rts
        assert ra2_run.compile_plan({"steps": steps}) == (replay_dir / "plan.txt").read_text(encoding="ascii")
        replay_game = self.start_rts_game(replay_dir)
        self._wait_nonempty(replay_dir / "result.txt")
        ra2_session.leave_game(replay_dir)
        assert replay_game.wait(10) == 0

        def outcomes(directory):
            events = (directory / "events.log").read_text(encoding="utf-8").splitlines()
            return [line for line in events if " qa native=" in line]

        assert outcomes(replay_dir) == outcomes(session_dir)
        self.attach_media(replay_dir, steps)
        passed = self.run_cli_verify(replay_dir)
        assert passed.returncode == 0, passed.stderr
        assert json.loads(passed.stdout)["recheck_passed"]

        # Must-fail on exported Session Evidence: remove the screenshot file -> exit 1.
        (replay_dir / "step-session_shot.png").unlink()
        failed = self.run_cli_verify(replay_dir)
        assert failed.returncode == 1, failed.stderr
        assert not json.loads(failed.stdout)["recheck_passed"]

    @staticmethod
    def _wait_nonempty(path, seconds=10.0):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if path.is_file() and path.stat().st_size > 0:
                return
            time.sleep(0.01)
        raise AssertionError(f"{path} did not appear")


class TestExitAssessmentAndReport:
    """Exit rules on synthetic debug.log and Syringe.log: raw exit codes stay visible,
    post-loop known 0xC0000005 passes as known_exit_issue, and in-match faults never qualify."""

    EVENTS_OK = (
        "native frame=250 ms=500000 qa play\n"
        "native frame=401 ms=510000 qa action=end arg=- due=151 elapsed=151\n"
        "native frame=401 ms=510000 qa finished result=complete\n"
        "native frame=404 ms=510200 qa exit queued=1\n"
    )
    DEBUG_OK = (
        "Starting skirmish...\n"
        "Adding event EXIT\n"
        "SawCompletion=1\n"
        "Processing EXIT event on frame 404\n"
        "Game loop finished.\n"
    )
    SYRINGE_POST_LOOP_AV = (
        "[10:00:01] SyringeDebugger::HandleException: Creating code hooks.\n"
        "[10:00:01] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x004A1234)!\n"
        "[10:00:02] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x004A1234)!\n"
        "[10:00:02] SyringeDebugger::HandleException: Exception (Code: 0x04242420 at 0x75101000)!\n"
        "[10:00:03] SyringeDebugger::HandleException: Exception (Code: 0xE06D7363 at 0x75102000)!\n"
        "[10:00:25] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x006B9999)!\n"
        "[10:00:25] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x006B9999)!\n"
        "[10:00:25] SyringeDebugger::Run: Done with exit code C0000005\n"
    )

    @pytest.fixture(autouse=True)
    def setup_evidence(self, tmp_path):
        self.folder = tmp_path
        (self.folder / "result.txt").write_text("complete\n", encoding="ascii")
        (self.folder / "events.log").write_text(self.EVENTS_OK, encoding="utf-8")
        (self.folder / "debug.log").write_text(self.DEBUG_OK, encoding="utf-8")
        (self.folder / "Syringe.log").write_text(self.SYRINGE_POST_LOOP_AV, encoding="utf-8")

    @staticmethod
    def base_report(**overrides):
        report = {
            "scenario_passed": True,
            "restored": True,
            "errors": [],
            "checks": [{"name": "动作顺序完整", "hits": 2, "passed": True}],
            "decoded_frames": 24,
            "launcher_exit": 0xC0000005,
        }
        report.update(overrides)
        return report

    def test_clean_exit_passes_with_clean_exit_true_and_known_exit_issue_false(self):
        (self.folder / "Syringe.log").write_text(
            "[10:00:25] SyringeDebugger::Run: Done with exit code 0\n", encoding="utf-8"
        )
        report = self.base_report(launcher_exit=0)
        ra2_use.assess_exit(self.folder, report)
        assert (report["engine_exit"], report["launcher_exit"], report["loop_finished"],
             report["clean_exit"], report["known_exit_issue"], report["passed"]) == ("0", 0, True, True, False, True)

    def test_post_loop_c0000005_passes_as_known_exit_issue_and_keeps_raw_exit_codes(self):
        report = self.base_report()
        ra2_use.assess_exit(self.folder, report)
        assert (report["engine_exit"], report["launcher_exit"], report["loop_finished"],
             report["clean_exit"], report["known_exit_issue"], report["passed"]) == ("C0000005", 0xC0000005, True, False, True, True)

    def test_post_loop_teardown_delay_and_midnight_wrap_qualify_while_earlier_fault_fails(self):
        # Live teardown pattern: two identical post-loop ntdll 0xC0000005 lines 1s apart, followed 4s later by Done.
        delayed_teardown = (
            "[11:32:30] SyringeDebugger::HandleException: Creating code hooks.\n"
            "[11:32:30] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x004A1234)!\n"
            "[11:32:30] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x004A1234)!\n"
            "[11:32:31] SyringeDebugger::HandleException: Exception (Code: 0x04242420 at 0x75101000)!\n"
            "[11:32:44] SyringeDebugger::HandleException: Exception (Code: 0xE0434F4E at 0x75102000)!\n"
            "[11:32:53] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x76FF430D)!\n"
            "[11:32:54] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x76FF430D)!\n"
            "[11:32:57] SyringeDebugger::Run: Done with exit code C0000005\n"
        )
        (self.folder / "Syringe.log").write_text(delayed_teardown, encoding="utf-8")
        report = self.base_report()
        ra2_use.assess_exit(self.folder, report)
        assert (report["clean_exit"], report["known_exit_issue"], report["passed"]) == (False, True, True)

        # Midnight wraparound within 0..2s pair and 0..10s Done window also qualifies.
        midnight_wrap = (
            "[23:59:58] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x76FF430D)!\n"
            "[23:59:59] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x76FF430D)!\n"
            "[00:00:03] SyringeDebugger::Run: Done with exit code C0000005\n"
        )
        (self.folder / "Syringe.log").write_text(midnight_wrap, encoding="utf-8")
        wrap_report = self.base_report()
        ra2_use.assess_exit(self.folder, wrap_report)
        assert (wrap_report["clean_exit"], wrap_report["known_exit_issue"], wrap_report["passed"]) == (False, True, True)

        # Earlier fault (>10s before Done, or >2s apart) is rejected.
        for bad_log in [
            delayed_teardown.replace("[11:32:57]", "[11:33:05]"),  # 11s after second fault
            delayed_teardown.replace("[11:32:53]", "[11:32:50]"),  # 4s between first and second fault
        ]:
            (self.folder / "Syringe.log").write_text(bad_log, encoding="utf-8")
            bad_report = self.base_report()
            ra2_use.assess_exit(self.folder, bad_report)
            assert (bad_report["clean_exit"], bad_report["known_exit_issue"], bad_report["passed"]) == (False, False, False)

    def test_post_loop_engine_exit_one_with_launcher_av_qualifies_when_no_unhandled_faults(self):
        (self.folder / "Syringe.log").write_text(
            "[10:00:01] SyringeDebugger::HandleException: Creating code hooks.\n"
            "[10:00:01] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x004A1234)!\n"
            "[10:00:01] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x004A1234)!\n"
            "[10:00:01] SyringeDebugger::HandleException: Exception (Code: 0x04242420 at 0x75101000)!\n"
            "[10:00:25] SyringeDebugger::Run: Done with exit code 1\n",
            encoding="utf-8",
        )
        report = self.base_report()
        ra2_use.assess_exit(self.folder, report)
        assert (report["engine_exit"], report["clean_exit"], report["known_exit_issue"], report["passed"]) == ("1", False, True, True)

    def test_in_match_fault_is_never_accepted_as_known_exit_issue(self):
        in_match_cases = [
            # Extra access violation during the match (10:00:12, before shutdown at 10:00:25).
            self.SYRINGE_POST_LOOP_AV.replace(
                "[10:00:25] SyringeDebugger::Run:",
                "[10:00:12] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x00550000)!\n"
                "[10:00:25] SyringeDebugger::Run:",
            ),
            # Fault timestamp does not match the Done with exit code timestamp (in-match crash).
            self.SYRINGE_POST_LOOP_AV.replace("[10:00:25] SyringeDebugger::HandleException:",
                                              "[10:00:14] SyringeDebugger::HandleException:"),
            # Non-whitelisted exception code (integer divide-by-zero) during the match.
            self.SYRINGE_POST_LOOP_AV.replace(
                "0xE06D7363", "0xC0000094"
            ),
        ]
        for idx, syringe_log in enumerate(in_match_cases):
            (self.folder / "Syringe.log").write_text(syringe_log, encoding="utf-8")
            report = self.base_report()
            ra2_use.assess_exit(self.folder, report)
            assert not report["known_exit_issue"]
            assert not report["clean_exit"]
            assert not report["passed"]
            assert report["launcher_exit"] == 0xC0000005

    def test_window_close_fallback_or_missing_loop_end_is_never_known_exit_issue(self):
        # Fallback window-close in events.log
        (self.folder / "events.log").write_text(
            self.EVENTS_OK + "native frame=404 ms=515200 qa exit fallback=window-close\n", encoding="utf-8"
        )
        report = self.base_report()
        ra2_use.assess_exit(self.folder, report)
        assert not report["known_exit_issue"]
        assert not report["passed"]

        # Restore events.log, remove Game loop finished. from debug.log (crash inside game loop)
        (self.folder / "events.log").write_text(self.EVENTS_OK, encoding="utf-8")
        (self.folder / "debug.log").write_text(
            "Adding event EXIT\nSawCompletion=1\nProcessing EXIT event on frame 404\n", encoding="utf-8"
        )
        report = self.base_report()
        ra2_use.assess_exit(self.folder, report)
        assert not report["loop_finished"]
        assert not report["known_exit_issue"]
        assert not report["passed"]

    def test_render_report_reassesses_legacy_post_loop_exit_only_in_html_preserving_disk_json(self):
        legacy = self.base_report(engine_exit="C0000005", passed=False, known_exit_issue=False)
        ra2_use.write_json(self.folder / "report.json", legacy)
        ra2_use.render_report(self.folder)

        # Disk JSON is untouched; raw exit codes and original verdict stay preserved.
        on_disk = json.loads((self.folder / "report.json").read_text(encoding="utf-8"))
        assert (on_disk["passed"], on_disk["known_exit_issue"], on_disk["engine_exit"]) == (False, False, "C0000005")

        page = (self.folder / "index.html").read_text(encoding="utf-8")
        start = page.index('id="payload">') + len('id="payload">')
        payload = json.loads(page[start:page.index("</script>", start)])["report"]
        assert (payload["original_passed"], payload["known_exit_issue"], payload["passed"],
             payload["clean_exit"], payload["engine_exit"], payload["launcher_exit"]) == (False, True, True, False, "C0000005", 0xC0000005)
