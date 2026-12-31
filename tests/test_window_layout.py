"""Launcher-side window layout: place a window without activating it.

Each test creates its own small tool window, shown without activation, and
destroys it. No other window is moved, activated or hidden.
"""
import ctypes
import os
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

import pytest

from ra2_use import window as ra2_use_window

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                   wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetSystemMetrics.argtypes = [ctypes.c_int]

WS_POPUP, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80000000, 0x80, 0x08000000
SW_SHOWNOACTIVATE = 4
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79


class TestWindowLayout:
    @pytest.fixture(autouse=True)
    def tool_window(self, request):
        self.left, self.top, self.width, self.height = (
            user32.GetSystemMetrics(i) for i in (SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN,
                                                 SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN))
        self.window = user32.CreateWindowExW(WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, "STATIC", "RA2-use test",
                                             WS_POPUP, self.left + 40, self.top + 40, 120, 80, None, None, None, None)
        if not self.window:
            pytest.skip("no desktop to create a window on")
        request.addfinalizer(lambda: user32.DestroyWindow(self.window))
        user32.ShowWindow(self.window, SW_SHOWNOACTIVATE)

    def test_window_moves_to_the_requested_position_without_the_foreground(self):
        state = ra2_use_window.place(self.window, os.getpid(), self.left + 200, self.top + 120)
        assert state == dict(x=self.left + 200, y=self.top + 120, width=120, height=80,
                                     visible=True, minimized=False, foreground=False)
        assert user32.GetForegroundWindow() != self.window

    def test_window_of_another_process_is_refused_and_not_moved(self):
        before = ra2_use_window.window_state(self.window)
        with pytest.raises(ValueError):
            ra2_use_window.place(self.window, os.getpid() + 4, self.left + 200, self.top + 120)
        assert ra2_use_window.window_state(self.window) == before

    def test_position_off_every_screen_is_refused_and_the_window_stays_visible(self):
        before = ra2_use_window.window_state(self.window)
        for x, y in ((self.left + self.width + 50, self.top + 40), (self.left - 500, self.top + 40),
                     (self.left + 40, self.top + self.height + 50)):
            with pytest.raises(ValueError):
                ra2_use_window.place(self.window, os.getpid(), x, y)
        assert ra2_use_window.window_state(self.window) == before

    def test_hidden_window_is_refused(self):
        user32.ShowWindow(self.window, 0)  # this test's own window
        with pytest.raises(ValueError):
            ra2_use_window.place(self.window, os.getpid(), self.left + 200, self.top + 120)
        assert not ra2_use_window.window_state(self.window)["visible"]


class TestLaunchWithoutActivation:
    def test_child_is_asked_to_show_its_window_without_activating_it(self):
        # The child reports the show state Windows handed it; it opens no window.
        code = ("import ctypes, ctypes.wintypes as w\n"
                "class S(ctypes.Structure):\n"
                "    _fields_ = [('cb', w.DWORD), ('a', w.LPWSTR), ('b', w.LPWSTR), ('c', w.LPWSTR)] + "
                "[(n, w.DWORD) for n in 'defghijk'] + [('show', w.WORD)]\n"
                "s = S(); ctypes.windll.kernel32.GetStartupInfoW(ctypes.byref(s))\n"
                "print(s.k & 1, s.show)\n")
        # The venv redirector starts another process and loses STARTF_USESHOWWINDOW.
        interpreter = Path(sys.base_prefix) / "python.exe"
        child = ra2_use_window.launch([interpreter, "-c", code], stdout=subprocess.PIPE,
                                      creationflags=subprocess.CREATE_NO_WINDOW)
        out, _ = child.communicate(timeout=30)
        assert out.split() == [b"1", b"4"]  # STARTF_USESHOWWINDOW, SW_SHOWNOACTIVATE
