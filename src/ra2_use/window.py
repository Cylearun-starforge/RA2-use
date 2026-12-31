"""Launcher-side window layout for a QA run under Logical focus.

A launcher or adapter uses this to start the game without taking the user's
foreground and to put the game window at a requested position. The window stays
visible: Windows Graphics Capture needs it on screen and not minimised. Nothing
here starts a game by itself, and nothing here hides a window.

Some renderers ignore SW_SHOWNOACTIVATE on window creation. RA2Use.dll restores
the pre-launch foreground window passed in RA2USE_RESTORE_HWND before writing
game.ready. Inspect the window state returned by `place` to confirm placement.
"""
import ctypes
import subprocess
import threading
from contextlib import contextmanager
from ctypes import wintypes

API_VERSION = 1

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_enum_window_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_user32.EnumWindows.argtypes = [_enum_window_proc, wintypes.LPARAM]
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, wintypes.UINT]
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.IsIconic.argtypes = [wintypes.HWND]
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetSystemMetrics.argtypes = [ctypes.c_int]
_user32.MonitorFromRect.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD]
_user32.MonitorFromRect.restype = wintypes.HANDLE
_user32.SetThreadDpiAwarenessContext.argtypes = [wintypes.HANDLE]
_user32.SetThreadDpiAwarenessContext.restype = wintypes.HANDLE
_user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
_user32.GetClipCursor.argtypes = [ctypes.POINTER(wintypes.RECT)]
_user32.ClipCursor.argtypes = [ctypes.POINTER(wintypes.RECT)]

_SWP_NOSIZE, _SWP_NOZORDER, _SWP_NOACTIVATE = 0x0001, 0x0004, 0x0010
_SW_SHOWNOACTIVATE = 4


def launch(args, **popen):
    """Start a process asking it to show its first window without activating it.

    Takes the arguments of subprocess.Popen and returns the Popen object. The
    show state is a request to the started process: a program that passes an
    explicit state to ShowWindow, or calls SetForegroundWindow, ignores it
    (gamemd.exe does so on startup; pair with RA2USE_RESTORE_HWND in the QA host
    and check `window_state(...)["foreground"]` after game.ready).
    """
    if "startupinfo" in popen:
        raise ValueError("launch sets startupinfo itself.")
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = _SW_SHOWNOACTIVATE
    return subprocess.Popen(args, startupinfo=info, **popen)


def owner(window):
    pid = wintypes.DWORD()
    return pid.value if _user32.GetWindowThreadProcessId(window, ctypes.byref(pid)) else None


def foreground_window():
    """Handle of the current OS foreground window as an integer (0 if none)."""
    return int(_user32.GetForegroundWindow() or 0)


def window_state(window):
    """Position, size and visibility of a window, and whether it is the foreground window."""
    rect = wintypes.RECT()
    if not _user32.GetWindowRect(window, ctypes.byref(rect)):
        raise OSError(ctypes.get_last_error(), "Window not found.")
    return dict(x=rect.left, y=rect.top, width=rect.right - rect.left, height=rect.bottom - rect.top,
                visible=bool(_user32.IsWindowVisible(window)), minimized=bool(_user32.IsIconic(window)),
                foreground=foreground_window() == int(window))


def virtual_screen():
    """Virtual desktop bounds `(left, top, width, height)` in the caller's coordinate space."""
    return tuple(_user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))


@contextmanager
def _physical_pixels():
    previous = _user32.SetThreadDpiAwarenessContext(-4)  # PER_MONITOR_AWARE_V2
    try:
        yield bool(previous)
    finally:
        if previous:
            _user32.SetThreadDpiAwarenessContext(previous)


def _clip_rect():
    rect = wintypes.RECT()
    if _user32.GetClipCursor(ctypes.byref(rect)):
        return rect.left, rect.top, rect.right, rect.bottom


def _desktop_rect():
    x, y, width, height = virtual_screen()
    if width > 0 and height > 0:
        return x, y, x + width, y + height


def _client_rect(hwnd):
    rect = wintypes.RECT()
    if not _user32.GetClientRect(hwnd, ctypes.byref(rect)):
        return None
    origin = wintypes.POINT()
    if rect.right > 0 and rect.bottom > 0 and _user32.ClientToScreen(hwnd, ctypes.byref(origin)):
        return origin.x, origin.y, origin.x + rect.right, origin.y + rect.bottom


class CursorClipGuard:
    """Release only a new, exact game-client constraint on an initially free desktop."""

    def __init__(self):
        self.trace = {}

    def __enter__(self):
        self.clients = []
        self.game = None
        self._startup_pid = None
        self._ambiguous = None
        with _physical_pixels() as physical:
            self.desktop = _desktop_rect() if physical else None
            self.initial = _clip_rect() if physical else None
        self.trace = dict(desktop=self.desktop, before_launch=self.initial, clients=self.clients,
                          samples=0, restricted_samples=0, releases=0, release_failures=0, after_exit=None)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._monitor = threading.Thread(target=self._watch, name="QA cursor guard", daemon=True)
        self._monitor.start()
        return self

    def _watch(self):
        # Session callers and shutdown waits can block for many seconds.
        while not self._stop.wait(0.04):
            with self._lock, _physical_pixels() as physical:
                if physical:
                    self._check()

    def observe_startup(self, running_pid):
        """Keep checking a validated game even during a blocking pre-handshake shutdown."""
        with self._lock, _physical_pixels() as physical:
            self._startup_pid = running_pid
            if physical:
                self._check()

    def stop_startup(self):
        with self._lock:
            if self._startup_pid:
                self.game = None
                self._startup_pid = None

    def _match_startup(self, pid, clip):
        @_enum_window_proc
        def inspect(hwnd, _):
            if owner(hwnd) == pid and _user32.IsWindowVisible(hwnd) and _client_rect(hwnd) == clip:
                self._remember(hwnd, pid, clip)
                return False
            return True

        _user32.EnumWindows(inspect, 0)

    def _remember(self, hwnd, pid, client):
        if client:
            self.game = (hwnd, pid)
            if client not in self.clients:
                self.clients.append(client)

    def observe(self, hwnd, pid):
        with self._lock, _physical_pixels() as physical:
            if not physical or not hwnd or not pid or owner(hwnd) != pid:
                return
            self._startup_pid = None
            self._remember(hwnd, pid, _client_rect(hwnd))
            self._check()

    def _check(self):
        clip = _clip_rect()
        if clip is None:
            return
        self.trace["samples"] += 1
        if self.desktop and clip != self.desktop:
            self.trace["restricted_samples"] += 1
        if clip == self._ambiguous:
            return
        self._ambiguous = None
        if not self.initial or self.initial != self.desktop or clip == self.desktop:
            return
        if _desktop_rect() != self.desktop:
            return
        if self._startup_pid:
            pid = self._startup_pid()
            if pid is None:
                return
            self.game = None
            self._match_startup(pid, clip)
            if self._startup_pid() != pid:
                return
        if not self.game:
            return
        hwnd, pid = self.game
        if clip not in self.clients:
            # A renderer can reposition itself after place().
            if owner(hwnd) != pid or _client_rect(hwnd) != clip:
                return
        # Windows does not report who clipped the cursor. An overlapping
        # foreground client could have imposed precisely the same constraint.
        foreground = foreground_window()
        if foreground and foreground != hwnd and _client_rect(foreground) == clip:
            self._ambiguous = clip
            return
        # The clip can survive its HWND. Reject a recycled HWND, and recheck
        # the shared desktop state immediately before clearing the clip.
        if owner(hwnd) in (pid, None) and clip == _clip_rect():
            released = _user32.ClipCursor(None)
            self.trace["releases" if released else "release_failures"] += 1

    def __exit__(self, exc_type, exc, tb):
        self._stop.set()
        self._monitor.join()
        with _physical_pixels() as physical:
            if physical:
                self._check()
                self.trace["after_exit"] = _clip_rect()


def _on_screen(x, y, width, height):
    # Entirely inside the desktop and on some monitor. A window that is partly or
    # wholly off screen may stop delivering frames to the recorder.
    left, top, wide, high = virtual_screen()
    rect = wintypes.RECT(x, y, x + width, y + height)
    return (left <= x and top <= y and x + width <= left + wide and y + height <= top + high
            and bool(_user32.MonitorFromRect(ctypes.byref(rect), 0)))


def place(window, pid, x, y):
    """Move the window of process `pid` so its top-left corner is at (x, y).

    Size, z-order and activation are left alone. `window` and `pid` are the two
    numbers in game.ready. A position that would put any part of the window off
    the desktop is refused, and so is a hidden or minimised window: this module
    does not show, restore or hide anything. Coordinates are those of the calling
    process (virtualised unless the caller is DPI aware). Returns `window_state`
    afterwards; compare it with the request, the renderer may move the window back.
    """
    window, pid = int(window), int(pid)
    if owner(window) != pid:
        raise ValueError("The window does not belong to that process.")
    state = window_state(window)
    if not state["visible"] or state["minimized"]:
        raise ValueError("The window is hidden or minimised.")
    if not _on_screen(x, y, state["width"], state["height"]):
        raise ValueError("That position would put the window off screen.")
    if not _user32.SetWindowPos(window, None, x, y, 0, 0, _SWP_NOSIZE | _SWP_NOZORDER | _SWP_NOACTIVATE):
        raise OSError(ctypes.get_last_error(), "The window could not be moved.")
    return window_state(window)
