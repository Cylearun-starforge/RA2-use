"""Fault reports through the Evidence API and the offline report command."""

import json
import subprocess
import sys

import pytest

import ra2_use


@pytest.fixture
def teardown_run(tmp_path):
    (tmp_path / "plan.txt").write_text("5 end - 0 0\n", encoding="ascii")
    (tmp_path / "events.log").write_text(
        "native frame=0 ms=20 qa module base=0x67000000 size=0x0000A000 name=Example.dll\n"
        "native frame=0 ms=20 qa module base=0x73000000 size=0x00160000 name=ntdll.dll\n"
        "native frame=81 ms=8040 qa action=end arg=- due=5 elapsed=5\n"
        "native frame=81 ms=8040 qa finished result=complete\n"
        "native frame=87 ms=8660 qa exit queued=1\n",
        encoding="ascii",
    )
    (tmp_path / "result.txt").write_text("complete\n", encoding="ascii")
    (tmp_path / "debug.log").write_text(
        "Adding event EXIT\nSawCompletion=1\nProcessing EXIT event on frame 87\nGame loop finished.\n",
        encoding="ascii",
    )
    (tmp_path / "Syringe.log").write_text(
        "[10:00:00] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x73000234)!\n" * 2
        + "[10:00:00] SyringeDebugger::Run: Done with exit code C0000005\n",
        encoding="ascii",
    )
    return dict(
        scenario_passed=True,
        restored=True,
        errors=[],
        checks=[dict(passed=True)],
        decoded_frames=24,
        launcher_exit=0xC0000005,
    )


def render(tmp_path, report):
    ra2_use.write_json(tmp_path / "report.json", report)
    original = (tmp_path / "report.json").read_bytes()
    ra2_use.render_report(tmp_path)
    assert (tmp_path / "report.json").read_bytes() == original
    page = (tmp_path / "index.html").read_text(encoding="utf-8")
    payload = json.loads(page.split('id="payload">', 1)[1].split("</script>", 1)[0])
    return page, payload


@pytest.fixture
def spawner_run(tmp_path, teardown_run):
    events = tmp_path / "events.log"
    events.write_text(
        "native frame=0 ms=10 qa module base=0x61000000 size=0x00048000 name=CnCNet-Spawner.dll\n"
        + events.read_text(encoding="ascii"),
        encoding="ascii",
    )
    (tmp_path / "debug.log").write_text(
        "[Spawner] Skip create AppMutex.\n"
        "[Spawner] Initialized YRpp Spawner (regular) Release Build 0.0.0.18\n"
        "Module CnCNet-Spawner.dll  base address : 0x61000000.\n"
        "Adding event EXIT\nProcessing EXIT event on frame 87\nGame loop finished. Average FPS = 12\n",
        encoding="ascii",
    )
    (tmp_path / "Syringe.log").write_text(
        "[10:00:00] SyringeDebugger::Run: Done with exit code 1 (1).\n", encoding="ascii"
    )
    return teardown_run


@pytest.mark.parametrize("version", ["0.0.0.17", "0.0.0.18"])
@pytest.mark.parametrize("recorded", [True, False])
def test_spawner_exit_without_statistics_still_requires_a_complete_run(tmp_path, spawner_run, recorded, version):
    report = spawner_run
    debug_path = tmp_path / "debug.log"
    debug_path.write_text(debug_path.read_text(encoding="ascii").replace("0.0.0.18", version), encoding="ascii")
    if not recorded:
        report.update(scenario_passed=False, decoded_frames=0, errors=["No recording"])
    ra2_use.assess_exit(tmp_path, report)
    assert report["expected_teardown"] and "fault" not in report
    assert report["passed"] is report["known_exit_issue"] is recorded
    assert report["engine_exit"] == "1" and report["launcher_exit"] == 0xC0000005
    events = (tmp_path / "events.log").read_text(encoding="ascii").split("qa action=")[0]
    debug = debug_path.read_text(encoding="ascii").split("Adding event EXIT")[0]
    assert ra2_use.evidence.spawner_debug_confirmed(events, debug)


@pytest.mark.parametrize(
    "filename, old, new",
    [
        ("debug.log", "[Spawner] Skip create AppMutex.\n", ""),
        ("debug.log", "[Spawner] Skip create AppMutex.", "[Spawner] Skip create AppMutex.\n" * 2),
        ("debug.log", "Release Build 0.0.0.18", "Release Build 0.0.0.16"),
        ("debug.log", "Release Build 0.0.0.18", "Release Build 0.0.0.170"),
        ("debug.log", "Release Build 0.0.0.18", "Release Build 0.0.0.18-test"),
        ("debug.log", "(regular)", "(CnCNetYR)"),
        ("debug.log", "Module CnCNet-Spawner.dll", "Module Other.dll"),
        ("debug.log", "0x61000000", "0x62000000"),
        ("debug.log", "Adding event EXIT", "Adding event EXIT\nSawCompletion=0"),
        ("debug.log", "Adding event EXIT", "Adding event EXIT\nSawCompletion="),
        ("debug.log", "Adding event EXIT", "Adding event EXIT\nSending game results."),
        ("debug.log", "Adding event EXIT", "Adding event EXIT\nAdding event EXIT"),
        ("debug.log", "Processing EXIT event on frame 87", "Processing EXIT event on frame 88"),
        ("debug.log", "Game loop finished.", "Game loop interrupted."),
        ("events.log", "name=CnCNet-Spawner.dll", "name=Other.dll"),
        ("events.log", "size=0x00048000", "size=0x00000000"),
        ("events.log", "exit queued=1", "exit queued=0"),
        ("events.log", "finished result=complete", "finished result=failed"),
        ("result.txt", "complete", "aborted"),
    ],
)
def test_spawner_cannot_bypass_missing_or_conflicting_evidence(tmp_path, spawner_run, filename, old, new):
    path = tmp_path / filename
    original = path.read_text(encoding="ascii")
    assert old in original
    path.write_text(original.replace(old, new), encoding="ascii")
    ra2_use.assess_exit(tmp_path, spawner_run)
    assert not (spawner_run["expected_teardown"] or spawner_run["known_exit_issue"] or spawner_run["passed"])


@pytest.mark.parametrize("filename", ["events.log", "debug.log"])
def test_spawner_markers_after_gameplay_do_not_confirm_startup(tmp_path, spawner_run, filename):
    path = tmp_path / filename
    lines = path.read_text(encoding="ascii").splitlines(keepends=True)
    split = 1 if filename == "events.log" else 3
    path.write_text("".join(lines[split:] + lines[:split]), encoding="ascii")
    ra2_use.assess_exit(tmp_path, spawner_run)
    assert not spawner_run["expected_teardown"] and not spawner_run["passed"]


def test_spawner_report_reassesses_only_the_recorded_teardown_fault_in_memory(tmp_path, spawner_run):
    report = dict(
        spawner_run, scenario_passed=False, decoded_frames=0, errors=["No recording"],
        expected_teardown=False, engine_exit="1", passed=False, known_exit_issue=False,
        fault=dict(
            source=None, code=None, address=None, module=None, offset=None, location=None, frame=87,
            action=dict(frame=81, verb="end", arg="-", due=5, elapsed=5),
        ),
    )
    _page, payload = render(tmp_path, report)
    shown = payload["report"]
    assert shown["expected_teardown"] and not payload["show_exit_codes"] and "fault" not in shown
    assert not shown["passed"] and shown["errors"] == ["No recording"]


def test_spawner_cannot_hide_a_truncated_launcher_failure(tmp_path, spawner_run):
    (tmp_path / "Syringe.log").write_text("[10:00:00] ", encoding="ascii")
    report = dict(spawner_run, launcher_exit=0xC0000374)
    ra2_use.assess_exit(tmp_path, report)
    assert not (report["passed"] or report["expected_teardown"])
    assert report["engine_exit"] == "unknown" and report["launcher_exit"] == 0xC0000374
    assert report["fault"]["source"] is None


def legacy_diagnostic(report):
    return dict(
        report, engine_exit="C0000005", passed=False, known_exit_issue=False, clean_exit=False,
        fault=dict(
            source="Syringe.log", code="0xC0000005", address="0x73000234", module="ntdll.dll",
            offset="0x234", location="ntdll.dll+0x234", frame=87,
            action=dict(frame=81, verb="end", arg="-", due=5, elapsed=5),
        ),
    )


@pytest.mark.parametrize("legacy, engine", [(False, "C0000005"), (False, "1"), (True, "C0000005")])
def test_confirmed_teardown_is_quiet_in_html_and_verify(
    tmp_path, teardown_run, monkeypatch, capsys, legacy, engine
):
    report = teardown_run
    if engine == "1":
        (tmp_path / "Syringe.log").write_text(
            "[10:00:00] SyringeDebugger::Run: Done with exit code 1\n", encoding="ascii"
        )
    ra2_use.assess_exit(tmp_path, report)
    assert report["passed"] and report["known_exit_issue"] and not report["clean_exit"]
    if legacy:
        report.pop("expected_teardown", None)
    page, payload = render(tmp_path, report)
    assert "已知退出异常" not in page and '<section class="fault">' not in page
    assert not payload["show_exit_codes"]
    assert (payload["report"]["engine_exit"], payload["report"]["launcher_exit"]) == (engine, 0xC0000005)
    monkeypatch.setattr(ra2_use.evidence, "_decode_video", lambda folder: (24, False))
    assert ra2_use.verify(tmp_path, {"steps": [[5, "end"]]}) == 0
    assert "original_engine_exit" not in json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("legacy", [False, True])
def test_diagnostic_failure_does_not_blame_a_confirmed_teardown(tmp_path, teardown_run, legacy):
    report = dict(teardown_run, scenario_passed=False, decoded_frames=0, errors=["No recording"])
    if legacy:
        report = legacy_diagnostic(report)
    else:
        ra2_use.assess_exit(tmp_path, report)
        assert report["expected_teardown"] and "fault" not in report
    page, payload = render(tmp_path, report)
    shown = payload["report"]
    assert not shown["passed"] and not shown["known_exit_issue"] and not shown["clean_exit"]
    assert shown["errors"] == ["No recording"] and "fault" not in shown
    assert not payload["show_exit_codes"] and '<section class="fault">' not in page


def test_legacy_teardown_does_not_obscure_an_independent_engine_fault(tmp_path, teardown_run):
    report = legacy_diagnostic(dict(teardown_run, scenario_passed=False))
    (tmp_path / "except.txt").write_text("Exception 0xC000001D at 0x00403000\n", encoding="ascii")
    page, payload = render(tmp_path, report)
    assert payload["show_exit_codes"] and not payload["report"]["passed"]
    assert payload["report"]["fault"]["source"] == "except.txt"
    assert "0xC000001D" in page.split("<video", 1)[0]


def test_a_different_recorded_fault_is_preserved_even_at_the_same_address(tmp_path, teardown_run):
    report = legacy_diagnostic(teardown_run)
    report["fault"]["frame"] = 65
    _page, payload = render(tmp_path, report)
    assert payload["show_exit_codes"] and not payload["report"]["passed"]
    assert payload["report"]["fault"] == report["fault"]


def test_forced_shutdown_cannot_be_quieted_by_a_matching_pair(tmp_path, teardown_run):
    report = dict(teardown_run, forced_shutdown=True)
    ra2_use.assess_exit(tmp_path, report)
    assert not (report["passed"] or report["known_exit_issue"] or report["expected_teardown"])
    page, payload = render(tmp_path, report)
    assert payload["show_exit_codes"] and "0xC0000005" in page.split("<video", 1)[0]


def test_same_exception_pair_before_ready_is_still_a_fault(tmp_path, teardown_run):
    for name in ("result.txt", "events.log", "debug.log"):
        (tmp_path / name).unlink()
    report = dict(teardown_run, scenario_passed=False, errors=["Process exited before game.ready"])
    ra2_use.assess_exit(tmp_path, report)
    assert not (report["passed"] or report["known_exit_issue"] or report["expected_teardown"])
    page, payload = render(tmp_path, report)
    assert payload["show_exit_codes"] and report["fault"]["code"] == "0xC0000005"
    assert "0xC0000005" in page.split("<video", 1)[0]


def test_unconfirmed_exit_code_remains_in_verification(tmp_path, teardown_run, monkeypatch, capsys):
    (tmp_path / "debug.log").unlink()
    ra2_use.assess_exit(tmp_path, teardown_run)
    ra2_use.write_json(tmp_path / "report.json", teardown_run)
    monkeypatch.setattr(ra2_use.evidence, "_decode_video", lambda folder: (24, False))
    assert ra2_use.verify(tmp_path, {"steps": [[5, "end"]]}) == 0
    assert json.loads(capsys.readouterr().out)["original_engine_exit"] == "C0000005"


def test_first_unexpected_exception_has_the_last_observed_frame_and_action(tmp_path):
    (tmp_path / "Syringe.log").write_text(
        "[10:00:01] SyringeDebugger::HandleException: Creating code hooks.\n"
        "[10:00:01] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x004A1234)!\n"
        "    EIP = 0x004A1234\n"
        "[10:00:02] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x004A1234)!\n"
        "[10:00:02] SyringeDebugger::HandleException: Exception (Code: 0x04242420 at 0x75101000)!\n"
        "[10:00:03] SyringeDebugger::HandleException: Exception (Code: 0xE0434352 at 0x75102000)!\n"
        "[10:00:15] SyringeDebugger::HandleException: Exception (Code: 0xC0000094 at 0x6123ABCD)!\n"
        "[10:00:16] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x76FF430D)!\n"
        "[10:00:16] SyringeDebugger::Run: Done with exit code C0000005 (3221225477).\n",
        encoding="ascii",
    )
    (tmp_path / "events.log").write_text(
        "native frame=0 ms=3400 qa module base=0x61230000 size=0x0000C000 name=Example.dll\n"
        "native frame=421 ms=51000 qa action=move arg=- due=171 elapsed=171\n"
        "native frame=428 ms=52000 qa action=key arg=F1 due=178 elapsed=178\n"
        "native frame=430 ms=52100 qa focus=0\n",
        encoding="ascii",
    )
    report = dict(scenario_passed=False, launcher_exit=0xC0000005)
    ra2_use.assess_exit(tmp_path, report)
    assert not report["passed"] and not report["known_exit_issue"]
    assert report["engine_exit"] == "C0000005" and report["launcher_exit"] == 0xC0000005
    assert report["fault"] == {
        "code": "0xC0000094",
        "address": "0x6123ABCD",
        "module": "Example.dll",
        "offset": "0xABCD",
        "location": "Example.dll+0xABCD",
        "frame": 430,
        "action": {"frame": 428, "verb": "key", "arg": "F1", "due": 178, "elapsed": 178},
        "source": "Syringe.log",
    }


def test_engine_exception_vetoes_a_matching_teardown_pair_and_points_to_the_earlier_action(tmp_path):
    (tmp_path / "Syringe.log").write_text(
        "[10:00:01] Loaded module C:\\Game\\Test.dll at 0x52100000 (size 0x00008000)\n"
        "[10:00:25] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x76FF430D)!\n"
        "[10:00:25] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x76FF430D)!\n"
        "[10:00:25] SyringeDebugger::Run: Done with exit code C0000005\n",
        encoding="ascii",
    )
    (tmp_path / "except.txt").write_text(
        "Exception code: C0000005 ACCESS_VIOLATION\n"
        "Trying to read from 00000004\n"
        "Registers: EAX=DEADBEEF EIP=52103456\n"
        "Current frame: 382\n",
        encoding="ascii",
    )
    (tmp_path / "events.log").write_text(
        "native frame=381 ms=50300 qa action=click arg=- due=31 elapsed=31\n"
        "native frame=401 ms=51000 qa action=end arg=- due=51 elapsed=51\n"
        "native frame=401 ms=51000 qa finished result=complete\n"
        "native frame=404 ms=51200 qa exit queued=1\n",
        encoding="ascii",
    )
    (tmp_path / "debug.log").write_text(
        "Adding event EXIT\nSawCompletion=1\nProcessing EXIT event on frame 404\nGame loop finished.\n",
        encoding="ascii",
    )
    (tmp_path / "result.txt").write_text("complete\n", encoding="ascii")
    report = dict(
        scenario_passed=True,
        restored=True,
        errors=[],
        checks=[dict(passed=True)],
        decoded_frames=24,
        launcher_exit=0xC0000005,
    )
    ra2_use.assess_exit(tmp_path, report)
    assert not report["known_exit_issue"] and not report["passed"]
    fault = report["fault"]
    assert fault["source"] == "except.txt"
    assert (fault["code"], fault["address"], fault["location"]) == (
        "0xC0000005",
        "0x52103456",
        "Test.dll+0x3456",
    )
    assert fault["frame"] == 382 and fault["action"]["verb"] == "click"


def test_debug_exception_reports_last_frame_without_guessing_an_image_in_a_gap(tmp_path):
    (tmp_path / "debug.log").write_text(
        "Module Early.dll  base address : 0x52100000.\n"
        "CurrentFrame = 105\n"
        "CurrentFrame = 188\n"
        "Unhandled exception 0xC000001D at 0x52103000\n",
        encoding="ascii",
    )
    (tmp_path / "events.log").write_text(
        "native frame=0 ms=18 qa module base=0x52100000 size=0x00003000 name=Early.dll\n"
        "native frame=0 ms=18 qa module base=0x52110000 size=0x00004800 name=Next.dll\n"
        "native frame=144 ms=9090 qa focus foreground=0\n",
        encoding="ascii",
    )
    report = dict(scenario_passed=False, launcher_exit=1)
    ra2_use.assess_exit(tmp_path, report)
    fault = report["fault"]
    assert (fault["source"], fault["frame"], fault["action"]) == ("debug.log", 188, None)
    assert (fault["code"], fault["address"]) == ("0xC000001D", "0x52103000")
    assert fault["module"] is fault["location"] is fault["offset"] is None


def test_truncated_syringe_keeps_a_failed_launcher_exit_separate_from_unknown_engine_fault(tmp_path):
    (tmp_path / "events.log").write_text(
        "native frame=114 ms=1660 qa action=end arg=- due=106 elapsed=106\n"
        "native frame=114 ms=1660 qa finished result=complete\n"
        "native frame=124 ms=2330 qa exit queued=1\n",
        encoding="ascii",
    )
    (tmp_path / "debug.log").write_text("Game loop finished. Average FPS = 13\n", encoding="ascii")
    (tmp_path / "Syringe.log").write_text(
        "[03:04:05] SyringeDebugger::HandleException: Exception (Code: 0xE06D7363 at 0x76D4B702)!\n"
        "[03:04:06] ",
        encoding="ascii",
    )
    report = dict(scenario_passed=False, launcher_exit=0xC0000374)
    ra2_use.assess_exit(tmp_path, report)
    assert report["loop_finished"] and not report["passed"] and not report["known_exit_issue"]
    assert report["engine_exit"] == "unknown" and report["launcher_exit"] == 0xC0000374
    fault = report["fault"]
    assert fault["code"] is fault["address"] is fault["location"] is fault["source"] is None
    assert fault["frame"] == 124 and fault["action"]["verb"] == "end"


def test_report_command_reconstructs_the_fault_before_the_video_and_preserves_legacy_json(tmp_path):
    legacy = '{"engine_exit":"C0000005","launcher_exit":1,"scenario_passed":false,"passed":false}'
    (tmp_path / "report.json").write_text(legacy, encoding="utf-8")
    (tmp_path / "Syringe.log").write_text(
        '[00:10:00] Loaded DLL "Extra.dll" base=0x50400000 size=0x00009000\n'
        "[00:12:00] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x50405678)!\n",
        encoding="ascii",
    )
    (tmp_path / "events.log").write_text(
        "native frame=392 ms=59591 qa action=state arg=</script> due=50 elapsed=52\n", encoding="ascii"
    )
    result = subprocess.run(
        [sys.executable, "-m", "ra2_use", "report", tmp_path],
        cwd=tmp_path,
        capture_output=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "report.json").read_text(encoding="utf-8") == legacy
    page = (tmp_path / "index.html").read_text(encoding="utf-8")
    summary = page.split("<video", 1)[0]
    assert "Extra.dll+0x5678" in summary and "0x50405678" in summary
    assert "0xC0000005" in summary and "392" in summary and "state" in summary
    assert "</script>" not in summary
    payload = json.loads(page.split('id="payload">', 1)[1].split("</script>", 1)[0])
    assert payload["report"]["fault"]["action"]["arg"] == "</script>"
    assert payload["report"]["launcher_exit"] == 1


def test_report_after_interruption_can_render_from_raw_logs_alone(tmp_path):
    (tmp_path / "events.log").write_text(
        "native frame=0 ms=100 qa module base=0x00400000 size=0x00880000 name=gamemd.exe\n"
        "native frame=88 ms=1000 qa action=select arg=AMCV due=40 elapsed=40\n",
        encoding="ascii",
    )
    (tmp_path / "except.txt").write_text(
        "Exception code: c0000005\nException address: 0x00557777\nCurrent frame: 89\n",
        encoding="ascii",
    )
    result = subprocess.run(
        [sys.executable, "-m", "ra2_use", "report", tmp_path],
        cwd=tmp_path,
        capture_output=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    page = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "gamemd.exe+0x157777" in page and "select AMCV" in page
    assert not (tmp_path / "report.json").exists()


@pytest.mark.parametrize("ip, accepted", [("73000234", True), ("67000234", False)])
def test_only_the_system_teardown_pair_qualifies_with_a_current_module_trace(
    tmp_path, teardown_run, ip, accepted
):
    log = tmp_path / "Syringe.log"
    log.write_text(log.read_text(encoding="ascii").replace("73000234", ip), encoding="ascii")
    report = teardown_run
    ra2_use.assess_exit(tmp_path, report)
    assert report["passed"] is report["known_exit_issue"] is report["expected_teardown"] is accepted
    if accepted:
        assert "fault" not in report
    else:
        assert report["fault"]["location"] == "Example.dll+0x234"


def test_exception_dump_uses_instruction_address_when_syringe_log_is_incomplete(tmp_path):
    (tmp_path / "Syringe.log").write_text(
        '[10:00:01] Module "Patch.dll" base=0x40000000 size=0x01000000\n'
        "[10:00:04] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at ",
        encoding="ascii",
    )
    (tmp_path / "except.txt").write_text(
        "Exception 0xC0000005 at 0x4000A123\nThe process tried to read from 0x00000000.\nFrame = 33\n",
        encoding="ascii",
    )
    report = dict(scenario_passed=False, launcher_exit=1)
    ra2_use.assess_exit(tmp_path, report)
    assert report["fault"]["source"] == "except.txt"
    assert report["fault"]["location"] == "Patch.dll+0xA123"
    assert report["fault"]["code"] == "0xC0000005"


def test_unexpected_exception_cannot_be_hidden_by_zero_status_codes(tmp_path):
    (tmp_path / "Syringe.log").write_text(
        "[12:00:05] SyringeDebugger::HandleException: Exception (Code: 0xC0000094 at 0x00451010)!\n"
        "[12:00:06] SyringeDebugger::Run: Done with exit code 0\n",
        encoding="ascii",
    )
    report = dict(scenario_passed=True, launcher_exit=0)
    ra2_use.assess_exit(tmp_path, report)
    assert not report["clean_exit"] and not report["passed"] and not report["known_exit_issue"]
    assert (report["engine_exit"], report["launcher_exit"]) == ("0", 0)
    assert report["fault"]["code"] == "0xC0000094"


def test_frame_only_exception_uses_debug_exception_details_when_syringe_is_truncated(tmp_path):
    (tmp_path / "Syringe.log").write_text("SyringeDebugger::HandleException: Exception (Code:")
    (tmp_path / "except.txt").write_text("Current frame: 177")
    (tmp_path / "debug.log").write_text("Unhandled exception 0xC000001D at 0x52103000")
    report = dict(scenario_passed=False, launcher_exit=1)
    ra2_use.assess_exit(tmp_path, report)
    fault = report["fault"]
    assert (fault["source"], fault["frame"]) == ("debug.log", 177)
    assert (fault["code"], fault["address"]) == ("0xC000001D", "0x52103000")


def test_module_name_with_trace_fields_is_decoded_only_for_fault_display(tmp_path):
    (tmp_path / "events.log").write_text(
        "native frame=0 ms=10 qa module base=0x52100000 size=0x9000 name_pct=Patch%20dump%3Dfoo%25.dll\n"
    )
    (tmp_path / "debug.log").write_text("Unhandled exception 0xC000001D at 0x52103000")
    report = dict(scenario_passed=False, launcher_exit=1)
    ra2_use.assess_exit(tmp_path, report)
    assert report["fault"]["location"] == "Patch dump=foo%.dll+0x3000"
