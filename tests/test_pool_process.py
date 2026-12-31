"""Synthetic launch checks and a real read-only query of our own Python child."""

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from ra2_use import game_process, pool_process, preflight, window
from ra2_use.preflight import qa_processes

RECORDER = Path("tools/Camera.exe")
NAMES = {11: "Syringe.exe", 22: "gamemd.exe", 33: "CAMERA.EXE"}
BIRTH = 133_000_000_000_000_001
REGISTERED = [{"pid": pid, "name": name.lower(), "birth": BIRTH + pid} for pid, name in NAMES.items()]


@pytest.fixture(autouse=True)
def processes(monkeypatch):
    listing = Mock(return_value=NAMES)
    monkeypatch.setattr(preflight, "qa_processes", listing)
    monkeypatch.setattr(window, "owner", Mock(return_value=22))
    return listing


@pytest.fixture
def tasklist(monkeypatch, processes):
    """Exercise the real CSV parser only after replacing its subprocess boundary."""
    output = Mock()
    monkeypatch.setattr(preflight.subprocess, "check_output", output)
    processes.side_effect = qa_processes
    return output


def _rows(*entries):
    return "".join(f'"{image}","{pid}","Console","1","32 K"\n' for pid, image in entries)


@pytest.fixture
def launch(monkeypatch):
    def image(handle, flags, path, length):
        path.value = str(Path("qa") / NAMES[handle - 100])
        return True

    def times(handle, created, *rest):
        birth = BIRTH + handle - 100
        created._obj.dwLowDateTime = birth & 0xFFFFFFFF
        created._obj.dwHighDateTime = birth >> 32
        return True

    kernel = Mock(spec=["OpenProcess", "QueryFullProcessImageNameW", "GetProcessTimes",
                        "WaitForSingleObject", "CloseHandle"])
    kernel.OpenProcess.side_effect = lambda access, inherit, pid: pid + 100
    kernel.QueryFullProcessImageNameW.side_effect = image
    kernel.GetProcessTimes.side_effect = times
    kernel.WaitForSingleObject.return_value = 258
    kernel.CloseHandle.return_value = True
    monkeypatch.setattr(game_process, "_kernel32", kernel)
    info = SimpleNamespace(launcher=SimpleNamespace(pid=11, poll=Mock(return_value=None)),
                           pid=22, running_pid=Mock(return_value=22), hwnd=123)
    recorder = SimpleNamespace(pid=33, poll=Mock(return_value=None))
    return info, recorder, kernel


def test_registration_round_trip_checks_originals_and_queries_read_only(launch, processes):
    info, recorder, kernel = launch
    captured = pool_process.capture(info, recorder, RECORDER)
    assert json.loads(json.dumps(captured)) == [*REGISTERED[:2], dict(REGISTERED[2], role="recorder")]
    assert info.launcher.poll.call_count == info.running_pid.call_count == recorder.poll.call_count == 2
    assert window.owner.call_args_list == [call(123), call(123)]
    assert pool_process.unexpected(captured, RECORDER) == []
    processes.assert_called_once_with(RECORDER)
    assert kernel.OpenProcess.call_args_list == [call(0x101000, False, pid) for pid in NAMES] * 2
    assert kernel.WaitForSingleObject.call_args_list == [call(pid + 100, 0) for pid in NAMES] * 2
    assert kernel.CloseHandle.call_args_list == [call(pid + 100) for pid in NAMES] * 2


def test_other_workers_recorder_checked_in_same_snapshot(launch, tasklist, monkeypatch):
    info, recorder, kernel = launch
    camera = pool_process.capture(info, recorder, RECORDER)
    default = Path("recorder.exe")
    monkeypatch.setitem(NAMES, 44, "recorder.exe")
    registered = camera + [{"pid": 44, "name": "recorder.exe", "birth": BIRTH + 44}]
    tasklist.return_value = _rows(*NAMES.items(), (777, "unrelated.exe"))
    assert pool_process.unexpected(registered, default) == []
    tasklist.assert_called_once()
    assert pool_process.unexpected(registered, RECORDER) == []
    tasklist.return_value += _rows((99, "camera.exe"), (88, "Recorder.exe"))
    assert pool_process.unexpected(registered, default) == [88, 99]
    camera[2]["birth"] -= 1
    assert pool_process.unexpected(registered, default) == [33, 88, 99]
    assert {item.args[2] for item in kernel.OpenProcess.call_args_list} == set(NAMES)


def test_default_recorder_retains_three_fields_and_one_argument_listing(launch, processes, monkeypatch):
    info, recorder, _ = launch
    default = Path("recorder.exe")
    monkeypatch.setitem(NAMES, 33, "Recorder.exe")
    captured = pool_process.capture(info, recorder, default)
    assert captured == [*REGISTERED[:2], dict(REGISTERED[2], name="recorder.exe")]
    assert pool_process.unexpected(captured, default) == []
    processes.assert_called_once_with(default)


def test_multiple_custom_recorders_and_unregistered_instances(launch, tasklist):
    info, recorder, _ = launch
    registered = pool_process.capture(info, recorder, RECORDER)
    registered.append(dict(registered[2], name="Alt.EXE", pid=45))
    tasklist.return_value = _rows((33, "Camera.exe"), (76, "ALT.exe"), (77, "camera.exe"))
    assert pool_process.unexpected(registered, Path("current.exe")) == [76, 77]
    tasklist.assert_called_once()


@pytest.mark.parametrize("bad", [
    {"role": "launcher"}, {"role": None}, {"name": "gamemd.exe"}, {"name": "Syringe.exe"},
    {"name": " camera.exe"}, {"name": "../camera.exe"}, {"name": r"sub\camera.exe"},
    {"name": "bad*.exe"}, {"name": "bad\x00.exe"}, {"name": "bad.exe:alt.exe"}, {"name": ""},
    {"name": "NUL.exe"}, {"name": ".exe"}, {"name": "x" * 252 + ".exe"}, {"name": "bad.cmd"},
])
def test_bad_recorder_registration_cannot_extend_snapshot(processes, bad):
    row = {**REGISTERED[2], "role": "recorder", **bad}
    with pytest.raises(ValueError):
        pool_process.unexpected([row], Path("recorder.exe"))
    processes.assert_not_called()


@pytest.mark.parametrize("pid", [0, 2**32, 22])
def test_invalid_or_duplicate_pid_across_recorder_names(tasklist, pid):
    tasklist.return_value = _rows((22, "gamemd.exe"), (pid, "Camera.exe"))
    with pytest.raises(ValueError, match="Invalid or duplicate"):
        qa_processes(Path("recorder.exe"), "camera.exe")


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("failed", ["launcher", "game", "recorder", "window"])
def test_lost_originals_reject_registration(launch, when, failed):
    info, recorder, kernel = launch
    check = {"launcher": info.launcher.poll, "game": info.running_pid,
             "recorder": recorder.poll, "window": window.owner}[failed]
    check.side_effect = [check.return_value, 0] if when == "after" else [0]
    with pytest.raises(RuntimeError, match="Lost"):
        pool_process.capture(info, recorder, RECORDER)
    assert kernel.OpenProcess.call_count == (3 if when == "after" else 0)


def test_capture_requires_distinct_pids_and_correct_image(launch):
    info, recorder, kernel = launch
    recorder.pid = info.pid
    with pytest.raises(RuntimeError, match="distinct"):
        pool_process.capture(info, recorder, RECORDER)
    kernel.OpenProcess.assert_not_called()
    recorder.pid = 33
    with pytest.raises(RuntimeError, match="wrong.exe"):
        pool_process.capture(info, recorder, Path("wrong.exe"))


@pytest.mark.parametrize("pid", [True, 0, -1, 2**32 + 11])
def test_capture_rejects_invalid_pid_before_dword_conversion(launch, pid):
    info, recorder, kernel = launch
    info.launcher.pid = pid
    with pytest.raises(ValueError):
        pool_process.capture(info, recorder, RECORDER)
    kernel.OpenProcess.assert_not_called()


@pytest.mark.parametrize("api", [
    "OpenProcess", "QueryFullProcessImageNameW", "GetProcessTimes", "WaitForSingleObject", "CloseHandle",
])
def test_read_failures_block_registration_and_admission(launch, api):
    info, recorder, kernel = launch
    failed = getattr(kernel, api)
    failed.side_effect = None
    failed.return_value = 0
    with pytest.raises((OSError, RuntimeError)):
        pool_process.capture(info, recorder, RECORDER)
    assert pool_process.unexpected(REGISTERED, RECORDER) == [11, 22, 33]
    assert kernel.CloseHandle.call_count == (0 if api == "OpenProcess" else 4)


def test_reused_pid_name_conflict_and_unknown_processes(launch, processes):
    _, _, kernel = launch
    assert pool_process.unexpected([], RECORDER) == [11, 22, 33]
    kernel.OpenProcess.assert_not_called()
    processes.return_value = {90: "recorder.exe", 22: "gamemd.exe", 11: "gamemd.exe", 5: "Syringe.exe"}
    registered = [dict(row, birth=BIRTH) for row in REGISTERED]
    assert pool_process.unexpected(registered, RECORDER) == [5, 11, 22, 90]
    kernel.OpenProcess.assert_called_once_with(0x101000, False, 22)
    processes.return_value = {}
    assert pool_process.unexpected(registered, RECORDER) == []


@pytest.mark.parametrize("bad", [
    {}, None, {"pid": True}, {"pid": 2**32}, {"pid": -1}, {"birth": False}, {"birth": 0},
    {"birth": 2**64}, {"name": "other.exe"}, {"name": None}, {"extra": 1},
])
def test_invalid_registration_blocks_even_an_empty_snapshot(processes, bad):
    processes.return_value = {}
    item = {**REGISTERED[0], **bad} if bad else bad
    with pytest.raises(ValueError):
        pool_process.unexpected([item], RECORDER)


def test_duplicate_or_conflicting_registration_and_failed_enumeration(processes):
    for item in (REGISTERED[0], dict(REGISTERED[0], birth=1)):
        with pytest.raises(ValueError):
            pool_process.unexpected([*REGISTERED, item], RECORDER)
    processes.side_effect = OSError("tasklist failed")
    with pytest.raises(OSError, match="tasklist"):
        pool_process.unexpected([], RECORDER)


def test_live_and_exited_python_child_with_stale_snapshot(processes):
    python = Path(sys.executable)
    with subprocess.Popen(
        [str(python), "-I", "-S", "-c", "import sys; sys.stdin.buffer.read(1)"],
        stdin=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW,
    ) as child:
        processes.return_value = {child.pid: python.name}
        name, birth = game_process.live_identity(child.pid)
        assert name == python.name.lower() and birth > 0
        registered = [{"pid": child.pid, "name": name, "birth": birth}]
        assert pool_process.unexpected(registered, python) == []
        assert pool_process.unexpected([dict(registered[0], birth=birth - 1)], python) == [child.pid]
    assert child.returncode == 0
    assert pool_process.unexpected(registered, python) == [child.pid]
    processes.return_value = {}
    assert pool_process.unexpected(registered, python) == []
