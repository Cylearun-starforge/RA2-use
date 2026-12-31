"""The Trace of the Action executor against the offline Verification code.

Synthetic Evidence only: the events come from replaying a Plan through the
executor with a fake host (`executor_checks.exe --replay`), plus hand-written
host lines for the volley. No game and no real run directory.

CMake builds the fake host. Override its path with RA2_USE_EXECUTOR_CHECKS.
"""
import subprocess

import pytest

from ra2_use import evidence as ra2_use
from tests import support

# Every Action kind of the existing Plan format.
STEPS = [
    [0, "select", "AMCV"],
    [18, "key", "F9"],
    [30, "move", 300, 400],
    [49, "click", 123, 534],
    [60, "hover", "AMCV", 0, 0],
    [87, "map", "AMCV", 1, 0],
    [100, "dump", "after_map"],
    [151, "end"],
]


def plan_line(step):
    """One Plan line, `<frame> <verb> <arg> <x> <y>`, as the launcher writes it."""
    at, verb, *args = step
    if verb == "key":
        return f"{at} key {args[0]} {ra2_use.KEYS[args[0]]} 0"
    if verb in ("move", "click"):
        return f"{at} {verb} - {args[0]} {args[1]}"
    if verb in ("hover", "map"):
        return f"{at} {verb} {args[0]} {args[1]} {args[2]}"
    return f"{at} {verb} {args[0] if args else '-'} 0 0"


# Host lines of a two-unit volley: the controller and one linked participant.
VOLLEY = [
    "native frame=300 ms=503300 cast type=AMCV id=11 cost=0 hp=100->100 controller=0",
    "native frame=300 ms=503300 fire caster=11 from=60,70 weapon=Salvo bullet=901 to=65,70 target=0",
    "native frame=300 ms=503300 cast type=E1 id=12 cost=0 hp=100->100 controller=11",
    "native frame=300 ms=503300 fire caster=12 from=61,70 weapon=Salvo bullet=902 to=65,70 target=0",
]


class TestExecutorTraceVerification:
    @pytest.fixture(autouse=True)
    def setup_evidence(self, tmp_path):
        self.folder = tmp_path
        plan = "".join(plan_line(step) + "\n" for step in STEPS)
        (self.folder / "plan.txt").write_text(plan, encoding="ascii")  # CRLF on disk, as the launcher writes it
        replay = subprocess.run([support.executor_binary(), "--replay", self.folder / "plan.txt"], capture_output=True, timeout=60)
        assert replay.returncode == 0, replay.stderr
        self.events = replay.stdout.decode("utf-8")
        assert self.events.endswith("\r\n")
        self.write_events(self.events.splitlines())
        (self.folder / "step-after_map.png").write_bytes(b"\x89PNG")
        self.spec = {"steps": STEPS, "checks": [
            ["dump 留痕", "dump=after_map money=10000 selected=1 aiming=0", 1, 1],
            ["面板文字", "text=synthetic", 1, 1],
        ]}

    def write_events(self, lines):
        (self.folder / "events.log").write_bytes("".join(line + "\r\n" for line in lines).encode("utf-8"))

    def failed(self):
        return [c["name"] for c in ra2_use.evaluate(self.folder, self.spec) if not c["passed"]]

    def test_plan_replayed_by_the_executor_passes_every_check(self):
        assert list(ra2_use.recorded_steps(self.folder)) == STEPS
        assert self.failed() == []

    def test_every_action_kind_leaves_one_trace_line(self):
        ra2_use.evaluate(self.folder, self.spec, save=True)
        events = (self.folder / "events.jsonl").read_text(encoding="utf-8")
        for step in STEPS:
            assert events.count(f'"action": "{step[1]}"') == 1, step

    def test_completed_plan_is_a_confirmed_exit(self):
        end = 250 + 151
        debug = ("Adding event EXIT\nSawCompletion=1\n"
                 f"Processing EXIT event on frame {end + 3}\nGame loop finished.\n")
        assert ra2_use.confirmed_exit(self.events.replace("\r\n", "\n"), debug)

    def test_one_pixel_change_to_a_saved_click_fails_verification(self):
        plan = self.folder / "plan.txt"
        text = plan.read_text(encoding="ascii")
        assert "49 click - 123 534" in text
        plan.write_text(text.replace("49 click - 123 534", "49 click - 124 534"), encoding="ascii")
        with pytest.raises(ValueError):
            ra2_use.verify(self.folder, self.spec)

    def test_missing_action_fails_the_order_check(self):
        lines = [line for line in self.events.splitlines() if " qa action=hover " not in line]
        self.write_events(lines)
        assert self.failed() == ["动作顺序完整"]

    def test_missing_snapshot_fails(self):
        (self.folder / "step-after_map.png").unlink()
        assert self.failed() == ["快照完整"]

    def test_wrong_volley_participant_fails_verification(self):
        self.spec["single_volley"] = True
        lines = self.events.splitlines()
        self.write_events(lines + VOLLEY)
        assert self.failed() == []
        wrong = [line.replace("cast type=E1 id=12 ", "cast type=E1 id=13 ") for line in VOLLEY]
        assert wrong != VOLLEY
        self.write_events(lines + wrong)
        assert self.failed() == ["同一帧向同一格协同发射"]
