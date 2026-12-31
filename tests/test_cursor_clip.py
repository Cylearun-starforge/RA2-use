"""Cursor confinement under Logical focus. All desktop operations use a fake user32."""

import json
import subprocess
import threading
from types import SimpleNamespace

import pytest

from ra2_use import cli, evidence, window
from tests.test_ra2_run import SAMPLE_SPAWN_INI, synthetic_yr

DESKTOP = (0, 0, 2560, 1440)
CLIENT = (884, 463, 2164, 1183)
MOVED = (59, 88, 1339, 808)
OTHER = (883, 463, 2164, 1183)
HWND = 4242
PID = 77
FOREGROUND_APP = 5454


class Desktop:
    """125% display, 1280x720 game client. Simulate the Win32 boundary only."""

    clip = DESKTOP
    client = CLIENT
    owner = PID
    foreground = 0
    dpi = -1  # DPI_AWARENESS_CONTEXT_UNAWARE
    next_clip = None
    screen = DESKTOP

    def __init__(self):
        self.released = threading.Event()

    def SetThreadDpiAwarenessContext(self, context):
        previous, self.dpi = self.dpi, context
        return previous

    def GetSystemMetrics(self, which):
        return (self.screen if self.dpi == -4 else (0, 0, 2048, 1152))[which - 76]

    def EnumWindows(self, callback, data):
        callback(HWND, data)
        return True

    def GetWindowThreadProcessId(self, hwnd, pid):
        if hwnd == FOREGROUND_APP:
            pid._obj.value = 234
            return 34
        if hwnd != HWND or self.owner is None:
            return 0
        pid._obj.value = self.owner
        return 12

    def GetForegroundWindow(self):
        return self.foreground

    def IsIconic(self, hwnd):
        return 0

    def IsWindowVisible(self, hwnd):
        return 1

    def GetWindowRect(self, hwnd, rect):
        r = rect._obj
        r.left, r.top, r.right, r.bottom = 700, 340, 1738, 954
        return 1

    def MonitorFromRect(self, rect, flags):
        return 1

    def SetWindowPos(self, hwnd, *args):
        assert hwnd == HWND
        self.client = MOVED
        return 1

    def GetClientRect(self, hwnd, rect):
        assert hwnd in (HWND, FOREGROUND_APP)
        rect._obj.right, rect._obj.bottom = (1280, 720) if self.dpi == -4 else (1024, 576)
        return 1

    def ClientToScreen(self, hwnd, point):
        assert hwnd in (HWND, FOREGROUND_APP)
        point._obj.x += self.client[0]
        point._obj.y += self.client[1]
        return 1

    def GetClipCursor(self, rect):
        if self.clip is None:
            return 0
        r = rect._obj
        r.left, r.top, r.right, r.bottom = self.clip
        if self.next_clip:
            self.clip, self.next_clip = self.next_clip, None
        return 1

    def ClipCursor(self, rect):
        assert rect is None  # Never set a new constraint.
        self.clip = DESKTOP
        self.released.set()
        return 1


@pytest.fixture
def desktop(monkeypatch):
    desktop = Desktop()
    monkeypatch.setattr(window, "_user32", desktop)
    return desktop


def test_releases_game_client_clip_at_game_ready_in_physical_pixels(desktop):
    with window.CursorClipGuard() as guard:
        desktop.clip = CLIENT
        guard.observe(HWND, PID)
        assert desktop.clip == DESKTOP
        assert desktop.dpi == -1  # Placement still uses the launcher's original coordinate space.


@pytest.mark.parametrize(
    "initial, owner, clip, replacement, expected",
    [
        (CLIENT, PID, CLIENT, None, CLIENT),
        (OTHER, PID, CLIENT, None, CLIENT),
        (DESKTOP, PID + 1, CLIENT, None, CLIENT),
        (DESKTOP, PID, OTHER, None, OTHER),
        (DESKTOP, PID, CLIENT, OTHER, OTHER),
    ],
)
def test_preserves_preexisting_unrelated_or_changing_constraints(
    desktop, initial, owner, clip, replacement, expected
):
    desktop.clip = initial
    with window.CursorClipGuard() as guard:
        desktop.owner = owner
        desktop.clip = clip
        desktop.next_clip = replacement
        guard.observe(HWND, PID)
    assert desktop.clip == expected


def test_skips_ambiguous_clip_matching_another_foreground_client(desktop):
    with window.CursorClipGuard() as guard:
        desktop.foreground = FOREGROUND_APP
        desktop.clip = CLIENT
        guard.observe(HWND, PID)
        desktop.foreground = 0  # The same clip can survive a focus change.
    assert desktop.clip == CLIENT


@pytest.mark.parametrize("clip, owner, expected", [
    (CLIENT, None, DESKTOP),  # Renderer kept the pre-placement clip.
    (MOVED, None, DESKTOP),
    (MOVED, PID + 1, MOVED),  # Someone else now owns this HWND.
    (OTHER, None, OTHER),
])
def test_cleans_up_validated_rectangles_when_the_game_disappears_on_timeout(
    desktop, clip, owner, expected
):
    with pytest.raises(TimeoutError):
        with window.CursorClipGuard() as guard:
            guard.observe(HWND, PID)
            desktop.client = MOVED
            guard.observe(HWND, PID)
            desktop.clip = clip
            desktop.owner = owner
            raise TimeoutError
    assert desktop.clip == expected


@pytest.mark.parametrize("initial, screen", [(None, DESKTOP), (DESKTOP, (-1920, 0, 4480, 1440))])
def test_does_not_release_when_desktop_is_unknown_or_has_changed(desktop, initial, screen):
    desktop.clip = initial
    with window.CursorClipGuard() as guard:
        desktop.screen = screen
        desktop.clip = CLIENT
        guard.observe(HWND, PID)
    assert desktop.clip == CLIENT


@pytest.mark.parametrize("client", [CLIENT, MOVED])
def test_releases_leaks_while_the_session_caller_is_idle(desktop, client):
    with window.CursorClipGuard() as guard:
        guard.observe(HWND, PID)
        desktop.client = desktop.clip = client  # The renderer may reposition the game itself.
        assert desktop.released.wait(1)
        assert desktop.clip == DESKTOP


@pytest.fixture
def staged_args(tmp_path, monkeypatch):
    game = tmp_path / "Game"
    game.mkdir()
    (game / "Syringe.exe").touch()
    (game / "gamemd.exe").write_bytes(synthetic_yr())
    (game / "spawnmap.ini").touch()
    (game / "spawn.ini").write_bytes(SAMPLE_SPAWN_INI)
    dll = tmp_path / "RA2Use.dll"
    dll.write_bytes("COMMANDLINK_QA_RUN".encode("utf-16-le"))
    folder = tmp_path / "Evidence"
    recorder = tmp_path / "recorder.exe"
    recorder.touch()
    monkeypatch.setattr(evidence, "RECORDER", recorder)
    monkeypatch.setattr(subprocess, "check_output", lambda *args, **kwargs: '"System","4","Services","0","24 K"')

    return ["run", "--session", "--game", str(game), "--dll", str(dll), "--out", str(folder)]


@pytest.mark.parametrize("mismatch", ["parent", "created", "image", "owner", "pid", "exited"])
def test_rejects_foreign_game_ready_before_placing_recording_or_terminating(
    desktop, tmp_path, staged_args, monkeypatch, processes, mismatch
):
    folder = tmp_path / "Evidence"
    if mismatch == "parent":
        processes.parent = 12
    if mismatch == "created":
        processes.created = 50  # Orphan of an earlier process with the same parent PID.
    if mismatch == "image":
        processes.image = tmp_path / "elsewhere/gamemd.exe"
    if mismatch == "owner":
        desktop.owner = 78
    if mismatch == "pid":
        processes.pid = 78
    if mismatch == "exited":
        processes.running = False

    def start(command, **kwargs):
        assert "executable" in kwargs, "recorder must not start"
        (folder / "game.ready").write_text(f"{HWND} {PID}")
        return SimpleNamespace(pid=11, wait=lambda timeout: 0, poll=lambda: 0)

    monkeypatch.setattr(subprocess, "Popen", start)
    assert cli.main(staged_args) == 1
    assert processes.terminated == [] and desktop.client == CLIENT
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    assert report["restored"] and any("game.ready" in error for error in report["errors"])


@pytest.mark.parametrize("parent", [11, 12])
def test_release_before_game_ready_requires_our_own_game(
    desktop, monkeypatch, staged_args, processes, parent
):
    processes.parent = parent
    processes.stalled = True
    initial_client = (640, 360, 1920, 1080)
    exits = iter([None, 99, 99])
    expected = DESKTOP if parent == 11 else initial_client

    def poll():
        code = next(exits)
        if code is not None:  # By the next poll, before game.ready or any shutdown cleanup.
            assert desktop.clip == expected
        return code

    def start(command, **kwargs):
        desktop.client = desktop.clip = initial_client
        return SimpleNamespace(pid=11, poll=poll, wait=lambda timeout: 99)

    monkeypatch.setattr(subprocess, "Popen", start)
    assert cli.main(staged_args) == 1
    assert desktop.clip == expected
    assert desktop.client == initial_client  # Never move a startup window.
    assert processes.terminated == ([301] if parent == 11 else [])


@pytest.mark.parametrize("running", [True, False])
def test_game_clipping_for_the_first_time_during_interrupted_startup_cleanup(
    desktop, staged_args, monkeypatch, processes, running
):
    started = False

    def poll():
        nonlocal started
        if started:
            raise KeyboardInterrupt
        started = True
        return None

    def wait(timeout):
        processes.running = running
        desktop.client = desktop.clip = (640, 360, 1920, 1080)
        assert desktop.released.wait(0.5) is running
        return 99

    def start(command, **kwargs):
        return SimpleNamespace(pid=11, poll=poll, wait=wait)

    monkeypatch.setattr(subprocess, "Popen", start)
    assert cli.main(staged_args) == 130
    assert desktop.clip == (DESKTOP if running else desktop.client)


def test_run_reports_and_releases_a_leak_on_shutdown_after_recorder_failure(
    desktop, tmp_path, monkeypatch, processes, staged_args
):
    folder = tmp_path / "Evidence"

    processes.stalled = True

    def exit_game(timeout):
        desktop.clip = MOVED
        desktop.owner = None
        processes.game_handle = 302  # A fresh lookup would point to a different object.
        return 99

    def start(command, **kwargs):
        if "executable" in kwargs:
            desktop.clip = CLIENT
            (folder / "game.ready").write_text(f"{HWND} {PID}")
            return SimpleNamespace(pid=11, wait=exit_game, poll=lambda: None)
        assert command[0] == str(tmp_path / "recorder.exe")
        return SimpleNamespace(wait=lambda timeout: 1, poll=lambda: 1)

    monkeypatch.setattr(subprocess, "Popen", start)
    assert cli.main(staged_args) == 1
    assert desktop.clip == DESKTOP
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    assert report["launcher_exit"] == 99 and report["restored"]
    cursor = report["window"]["cursor_clip"]
    assert cursor["before_launch"] == cursor["after_exit"] == cursor["desktop"] == list(DESKTOP)
    assert cursor["clients"] == [list(CLIENT), list(MOVED)]
    assert cursor["samples"] >= cursor["restricted_samples"] >= 2
    assert cursor["releases"] == 2 and cursor["release_failures"] == 0
    assert processes.terminated == [301]
