"""Offline Verification of the player-level native Action kinds.

Synthetic Evidence only: the events come from replaying a Plan through the
executor with a fake host in which every Action is accepted
(`executor_checks.exe --replay`). No game and no real run directory.

CMake builds the fake host. Override its path with RA2_USE_EXECUTOR_CHECKS.
"""
import subprocess

import pytest

from ra2_use import evidence as ra2_use
from tests import support

# Every native Action kind, as a scenario writes it.
STEPS = [
    [0, "select-id", "11"],
    [5, "select-add", "12,13"],
    [8, "deploy"],
    [10, "move-to", 45, 52],
    [20, "attack-id", "77"],
    [30, "produce", "E1"],
    [40, "place", "GAPOWR", 46, 53],
    [50, "state", "after_place"],
    [60, "end"],
]
# The same Plan as the launcher saves it: `<frame> <verb> <arg> <x> <y>`.
PLAN = [
    "0 select-id 11 0 0",
    "5 select-add 12,13 0 0",
    "8 deploy - 0 0",
    "10 move-to - 45 52",
    "20 attack-id 77 0 0",
    "30 produce E1 0 0",
    "40 place GAPOWR 46 53",
    "50 state after_place 0 0",
    "60 end - 0 0",
]
NATIVE_CHECK = "原生动作留痕"


class TestNativeActionVerification:
    @pytest.fixture(autouse=True)
    def setup_evidence(self, tmp_path):
        self.folder = tmp_path
        self.plan = self.folder / "plan.txt"
        self.plan.write_text("".join(line + "\n" for line in PLAN), encoding="ascii")
        replay = subprocess.run([support.executor_binary(), "--replay", self.plan], capture_output=True, timeout=60)
        assert replay.returncode == 0, replay.stderr
        self.lines = replay.stdout.decode("utf-8").splitlines()
        self.write_events(self.lines)
        self.spec = {"steps": STEPS, "checks": []}

    def write_events(self, lines):
        (self.folder / "events.log").write_bytes("".join(line + "\r\n" for line in lines).encode("utf-8"))

    def failed(self):
        return [c["name"] for c in ra2_use.evaluate(self.folder, self.spec) if not c["passed"]]

    def replace_line(self, old, new):
        lines = [line.replace(old, new) for line in self.lines]
        assert lines != self.lines, old
        self.write_events(lines)

    def tamper_plan(self, old, new):
        text = self.plan.read_text(encoding="ascii")
        assert old in text
        self.plan.write_text(text.replace(old, new), encoding="ascii")

    def test_saved_plan_with_every_native_kind_is_read_back(self):
        assert list(ra2_use.recorded_steps(self.folder)) == STEPS

    def test_plan_replayed_by_the_executor_passes_every_check(self):
        checks = ra2_use.evaluate(self.folder, self.spec)
        assert [c["name"] for c in checks if not c["passed"]] == []
        assert [c["hits"] for c in checks if c["name"] == NATIVE_CHECK] == [8]

    def test_every_native_kind_leaves_one_action_line(self):
        ra2_use.evaluate(self.folder, self.spec, save=True)
        events = (self.folder / "events.jsonl").read_text(encoding="utf-8")
        for step in STEPS:
            assert events.count(f'"action": "{step[1]}"') == 1, step

    def test_changed_parameter_of_a_saved_native_action_fails_verification(self):
        for old, new in [
            ("10 move-to - 45 52", "10 move-to - 45 53"),          # one cell
            ("20 attack-id 77 0 0", "20 attack-id 78 0 0"),        # another target
            ("5 select-add 12,13 0 0", "5 select-add 12,14 0 0"),  # another unit
            ("0 select-id 11 0 0", "0 select-add 11 0 0"),         # replace became add
            ("30 produce E1 0 0", "30 produce E2 0 0"),
            ("40 place GAPOWR 46 53", "40 place GAPOWR 47 53"),
            ("50 state after_place 0 0", "50 state other 0 0"),
        ]:
            self.plan.write_text("".join(line + "\n" for line in PLAN), encoding="ascii")
            self.tamper_plan(old, new)
            with pytest.raises(ValueError):
                ra2_use.verify(self.folder, self.spec)

    def test_unused_field_of_a_saved_native_action_must_stay_empty(self):
        for old, new in [
            ("20 attack-id 77 0 0", "20 attack-id 77 45 0"),
            ("10 move-to - 45 52", "10 move-to E1 45 52"),
            ("30 produce E1 0 0", "30 produce E1 0 1"),
            ("8 deploy - 0 0", "8 deploy AMCV 0 0"),
            ("8 deploy - 0 0", "8 deploy - 1 0"),
        ]:
            self.plan.write_text("".join(line + "\n" for line in PLAN), encoding="ascii")
            self.tamper_plan(old, new)
            with pytest.raises(ValueError):
                ra2_use.verify(self.folder, self.spec)

    def test_trace_that_disagrees_with_the_plan_fails(self):
        for old, new in [
            ("qa native=move-to units=3 cell=45,52 result=accepted", "qa native=move-to units=3 cell=45,53 result=accepted"),
            ("qa native=attack-id units=3 target=77 result=accepted", "qa native=attack-id units=3 target=78 result=accepted"),
            ("qa native=select-add units=12,13 result=accepted", "qa native=select-add units=12 result=accepted"),
            ("qa native=place type=GAPOWR cell=46,53 result=accepted", "qa native=place type=GAREFN cell=46,53 result=accepted"),
            ("qa state=after_place ", "qa state=other "),
        ]:
            self.replace_line(old, new)
            assert self.failed() == [NATIVE_CHECK]

    def test_refused_native_action_fails(self):
        self.replace_line("qa native=attack-id units=3 target=77 result=accepted",
                          "qa native=attack-id units=3 target=77 result=not-visible")
        assert self.failed() == [NATIVE_CHECK]

    def test_missing_outcome_line_fails(self):
        self.write_events([line for line in self.lines if " qa native=produce " not in line])
        assert self.failed() == [NATIVE_CHECK]

    def test_outcome_on_another_frame_than_its_action_fails(self):
        line = next(line for line in self.lines if " qa native=move-to " in line)
        frame = int(line.split("frame=")[1].split()[0])
        self.replace_line(line, line.replace(f"frame={frame} ", f"frame={frame + 1} "))
        assert self.failed() == [NATIVE_CHECK]

    def test_plan_without_native_actions_gets_no_native_check(self):
        self.plan.write_text("0 key F9 120 0\n5 end - 0 0\n", encoding="ascii")
        replay = subprocess.run([support.executor_binary(), "--replay", self.plan], capture_output=True, timeout=60)
        self.write_events(replay.stdout.decode("utf-8").splitlines())
        checks = ra2_use.evaluate(self.folder, {"steps": [[0, "key", "F9"], [5, "end"]], "checks": []})
        assert [(c["name"], c["passed"]) for c in checks] == [("动作顺序完整", True), ("快照完整", True)]
