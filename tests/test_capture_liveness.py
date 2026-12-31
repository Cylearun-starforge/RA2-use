"""The recorder's capture record (capture.json) as read by the offline code.

Synthetic Evidence only. The first record is the one the recorder's self-test
writes: 24 video samples of which 12 are repeats of a stalled frame.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from ra2_use import evidence as ra2_use

STALLED = {
    "version": 1, "samples": 24, "fresh": 12, "duration_ms": 1916,
    "longest_gap_ms": 1084, "longest_gap_at_ms": 416,
    "screenshots": [{"label": "stalled", "age_ms": 834}, {"label": "live", "age_ms": 0}],
}
LIVE = {
    "version": 1, "samples": 240, "fresh": 236, "duration_ms": 19916,
    "longest_gap_ms": 167, "longest_gap_at_ms": 5000,
    "screenshots": [{"label": "after_map", "age_ms": 83}],
}


def test_compiled_recorder_distinguishes_a_black_client_from_the_window_border(sample_media):
    captured = json.loads((sample_media / "capture.json").read_text(encoding="utf-8"))
    assert captured["nonblack"] == 10
    assert [(s["label"], s["black"]) for s in captured["screenshots"]] == [("stalled", False), ("live", True)]
    result = subprocess.run([ra2_use.RECORDER, "--verify", sample_media / "black.mp4"],
                            capture_output=True, timeout=40)
    assert result.returncode == 3 and result.stdout.strip() == b"2"
    assert b"black" in result.stderr


class TestCaptureLiveness:
    @pytest.fixture(autouse=True)
    def setup_evidence(self, tmp_path):
        self.folder = tmp_path

    def record(self, data):
        (self.folder / "capture.json").write_text(json.dumps(data), encoding="utf-8")

    def test_evidence_without_a_record_has_no_verdict(self):
        assert ra2_use.capture_liveness(self.folder) is None

    def test_a_long_recording_can_take_over_forty_seconds_to_decode(self, monkeypatch):
        self.record(dict(LIVE, samples=660, duration_ms=55000))

        def decode(command, *, timeout):
            if timeout < 55:
                raise subprocess.TimeoutExpired(command, timeout)
            return b"660"

        monkeypatch.setattr(subprocess, "check_output", decode)
        assert ra2_use.decoded_frames(self.folder) == 660

    def test_capture_that_kept_delivering_frames_is_live(self):
        self.record(LIVE)
        assert ra2_use.capture_liveness(self.folder) == dict(
            samples=240, fresh=236, longest_gap_ms=167, longest_gap_at_ms=5000, stale=[], live=True)

    def test_stalled_capture_is_not_live_although_every_sample_exists(self):
        self.record(STALLED)
        found = ra2_use.capture_liveness(self.folder)
        assert (found["samples"], found["fresh"], found["longest_gap_ms"]) == (24, 12, 1084)
        assert not found["live"]
        assert found["stale"] == ["stalled"]

    def test_screenshot_of_an_old_frame_is_not_live(self):
        self.record(dict(LIVE, screenshots=[{"label": "after_map", "age_ms": 501}]))
        found = ra2_use.capture_liveness(self.folder)
        assert found["stale"] == ["after_map"]
        assert not found["live"]

    @pytest.mark.parametrize(
        ("nonblack", "black_shot", "expected"), [(0, True, False), (235, True, False), (235, False, True)]
    )
    def test_fresh_samples_are_not_enough_to_prove_a_visible_picture(self, nonblack, black_shot, expected):
        self.record(dict(LIVE, nonblack=nonblack, screenshots=[dict(LIVE["screenshots"][0], black=black_shot)]))
        found = ra2_use.capture_liveness(self.folder)
        assert found["live"] is expected
        assert found["nonblack"] == nonblack
        assert found["black_screenshots"] == (["after_map"] if black_shot else [])

    @pytest.mark.parametrize("value", [None, -1, True, 237, 1.0])
    def test_rejects_bad_nonblack_count(self, value):
        self.record(dict(LIVE, nonblack=value, screenshots=[]))
        with pytest.raises(ValueError, match="capture.json"):
            ra2_use.capture_liveness(self.folder)

    @pytest.mark.parametrize("fields", [{}, {"black": 0}, {"black": "false"}])
    def test_new_records_require_a_boolean_for_each_screenshot(self, fields):
        self.record(dict(LIVE, nonblack=235, screenshots=[dict(LIVE["screenshots"][0], **fields)]))
        with pytest.raises(ValueError, match="capture.json"):
            ra2_use.capture_liveness(self.folder)

    def test_black_video_preserves_count_but_fails_verify_without_a_capture_record(self, monkeypatch, capsys):
        def all_black(cmd, **kwargs):
            raise subprocess.CalledProcessError(3, cmd, output=b"24\n")

        monkeypatch.setattr(subprocess, "check_output", all_black)
        (self.folder / "plan.txt").write_text("5 end - 0 0\n")
        (self.folder / "events.log").write_text("native frame=255 ms=2000 qa action=end arg=- due=5 elapsed=5\n")
        (self.folder / "result.txt").write_text("complete")
        (self.folder / "report.json").write_text('{"decoded_frames":24}')
        assert ra2_use.decoded_frames(self.folder) == 24
        assert ra2_use.verify(self.folder, {"steps": [[5, "end"]]}) == 1
        shown = json.loads(capsys.readouterr().out)
        assert shown["frames"] == 24 and shown["black_video"] and not shown["recheck_passed"]

    def test_record_that_cannot_be_read_is_an_error(self):
        for text in (
            "",
            "[]",
            '{"version": 2}',
            json.dumps(dict(LIVE, fresh="236")),
            json.dumps(dict(LIVE, fresh=241)),
            json.dumps(dict(LIVE, screenshots=[{"label": 1}])),
            json.dumps(dict(LIVE, screenshots=[{"label": "", "age_ms": 0}])),
            json.dumps(dict(LIVE, screenshots=[{"label": "shot", "age_ms": -1}])),
        ):
            (self.folder / "capture.json").write_text(text, encoding="utf-8")
            with pytest.raises(ValueError):
                ra2_use.capture_liveness(self.folder)


class TestVerificationReadsTheCaptureRecord:
    """Verify the recorder's synthetic 24-frame video with varied capture records."""
    SPEC = {"steps": [[0, "dump", "shot"], [5, "end"]], "checks": []}

    @pytest.fixture(autouse=True)
    def setup_evidence(self, tmp_path, sample_media, capsys):
        self.folder = tmp_path
        self.capsys = capsys
        shutil.copyfile(sample_media / "game.mp4", self.folder / "game.mp4")
        (self.folder / "plan.txt").write_text("0 dump shot 0 0\n5 end - 0 0\n", encoding="ascii")
        (self.folder / "events.log").write_text(
            "native frame=250 ms=500000 qa action=dump arg=shot due=0 elapsed=0\n"
            "native frame=255 ms=500330 qa action=end arg=- due=5 elapsed=5\n", encoding="utf-8")
        (self.folder / "step-shot.png").write_bytes(b"\x89PNG")
        (self.folder / "result.txt").write_text("complete\n")
        (self.folder / "report.json").write_text(json.dumps({"decoded_frames": 24}), encoding="utf-8")

    def verify(self):
        code = ra2_use.verify(self.folder, self.SPEC)
        return code, json.loads(self.capsys.readouterr().out)

    def test_evidence_without_a_record_verifies_as_before(self):
        code, shown = self.verify()
        assert code == 0
        assert sorted(shown) == ["checks", "frames", "original_engine_exit", "recheck_passed"]

    def test_live_capture_verifies_and_is_shown(self):
        (self.folder / "capture.json").write_text(json.dumps(
            dict(LIVE, samples=24, fresh=23, duration_ms=1916, screenshots=[{"label": "shot", "age_ms": 83}])), encoding="utf-8")
        code, shown = self.verify()
        assert code == 0
        assert shown["capture"]["fresh"] == 23

    @pytest.mark.parametrize("labels", [[], ["other"], ["shot", "shot"], ["shot", "extra"]])
    def test_live_frames_still_require_the_exact_planned_screenshots(self, labels):
        shots = [{"label": label, "age_ms": 0} for label in labels]
        self.folder.joinpath("capture.json").write_text(json.dumps(dict(LIVE, screenshots=shots)))
        code, shown = self.verify()
        assert code == 1 and not shown["recheck_passed"]
        assert any(not entry["passed"] for entry in shown["checks"])

    def test_stalled_capture_fails_verification_with_the_same_frame_count(self):
        (self.folder / "capture.json").write_text(json.dumps(
            dict(STALLED, screenshots=[{"label": "shot", "age_ms": 834}])), encoding="utf-8")
        code, shown = self.verify()
        assert code == 1
        assert (shown["frames"], shown["recheck_passed"]) == (24, False)
        assert shown["capture"]["stale"] == ["shot"]

    def payload(self):
        ra2_use.render_report(self.folder)
        page = (self.folder / "index.html").read_text(encoding="utf-8")
        start = page.index('id="payload">') + len('id="payload">')
        return json.loads(page[start:page.index("</script>", start)])

    def test_snapshot_labels_remain_the_target_mods_own_words(self):
        (self.folder / "events.jsonl").write_text('{"dump":"panel","frame":10,"video_ms":1000}\n')
        payload = self.payload()
        assert payload["events"][0]["dump"] == "panel"
        assert "选中基地车" not in (self.folder / "index.html").read_text(encoding="utf-8")

    def test_report_page_carries_the_capture_record(self):
        assert "capture" not in self.payload()["report"]
        (self.folder / "capture.json").write_text(json.dumps(STALLED), encoding="utf-8")
        capture = self.payload()["report"]["capture"]
        assert (capture["fresh"], capture["samples"], capture["live"]) == (12, 24, False)
        assert json.loads((self.folder / "report.json").read_text(encoding="utf-8")) == {"decoded_frames": 24}, "the recorded report stays as written"

    def test_render_report_tolerates_oserror_reading_capture_record(self, monkeypatch):
        capture_path = self.folder / "capture.json"
        capture_path.touch()
        read_text = Path.read_text

        def locked_capture(path, *args, **kwargs):
            if path == capture_path:
                raise PermissionError("locked capture.json")
            return read_text(path, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", locked_capture)
        capture = self.payload()["report"]["capture"]
        assert not capture["live"]
        assert "locked capture.json" in capture["error"]
