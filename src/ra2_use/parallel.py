"""Lifecycle of a single independently recorded game inside a pair or a pool."""

import re
import time
from contextlib import ExitStack
from threading import Lock

from . import evidence, run, window
from .staging import StagedGame


def upper_left(hwnd):
    state = window.window_state(hwnd)
    left, top, width, height = window.virtual_screen()
    return (left + max(0, min(40, width - state["width"])),
            top + max(0, min(40, height - state["height"])))


class ParallelGame:
    def __init__(self, name: str, staged: StagedGame, *, spec=None, plan=None, multi=False,
                 index=0, affinity=None, place_xy=upper_left):
        self.name = name
        self.staged = staged
        self.folder = staged.run_dir
        self.spec = spec
        self.plan = plan
        self.multi = multi
        self.index = index
        self.affinity = affinity
        self.place_xy = place_xy
        self.stack = ExitStack()
        self._close_lock = Lock()
        self.cursor = window.CursorClipGuard()
        self.info = self.recorder = self.report = None
        self.done = False

    def prepare(self):
        run._prepare_run(self.folder, self.spec, self.plan)
        self.stack.enter_context(self.staged)

    def close(self):
        # Ctrl+C can interrupt submit() after enqueueing but before we store its Future.
        # ExitStack alone does not serialize callbacks from two simultaneous close calls.
        with self._close_lock:
            self.stack.close()

    def start(self, memory, deadline, first=None):
        def watch(running_pid):
            memory.observe_child(self.index, running_pid)
            memory.check()
            if first is not None:
                first.check_alive()

        self.stack.enter_context(self.cursor)
        self.info = self.stack.enter_context(run._active_game(
            self.staged, cursor=self.cursor, timeout=remaining(deadline),
            place_xy=self.place_xy, on_startup=watch,
            launch_args=(f"-AFFINITY:{self.affinity}",) if self.affinity else (),
            extra_env={"RA2USE_RESTORE_HWND": str(window.foreground_window() or 0)},
        ))
        self.info.deadline = deadline
        if self.affinity:
            # A later extension may override the Ares startup option.
            self.info.window_layout["affinity_mask"] = memory.set_affinity(
                self.index, self.info.running_pid, self.affinity
            )
        if self.info.window_layout["place_error"]:
            raise RuntimeError(f"{self.name} window placement failed: {self.info.window_layout['place_error']}")
        self.check_alive(background=True)

    def check_alive(self, *, background=False):
        if (self.info.launcher.poll() is not None or self.info.running_pid() != self.info.pid
                or window.owner(self.info.hwnd) != self.info.pid):
            raise RuntimeError(f"Lost {self.name} game process or window")
        if self.recorder and self.recorder.poll() is not None:
            raise RuntimeError(f"Lost {self.name} recorder")
        if background:
            state = self.info.sample_window()
            if not state or not state["visible"] or state["minimized"] or state["foreground"]:
                raise RuntimeError(f"{self.name} game needs a visible, non-minimized background window")

    def record(self, memory):
        self.recorder = self.stack.enter_context(run._recording(self.staged, self.info, on_wait=memory.check))

    def playing(self):
        trace = self.staged.game_dir / "RA2Use/RA2Use.log"
        return trace.is_file() and re.search(rb"^native frame=\d+ ms=\d+ qa play\r?$", trace.read_bytes(), re.M)

    def poll(self):
        self.info.sample_window()
        result = self.folder / "result.txt"
        if result.is_file() and result.stat().st_size:
            self.done = True
        else:
            self.check_alive()

    def finish(self):
        # The game can read a different INI from the one the operator supplied.
        # The launcher's copy of the debug log is complete only after restoration.
        if self.multi and self.done:
            events = self.folder / "events.log"
            debug = self.folder / "debug.log"
            if not (events.is_file() and debug.is_file() and evidence.spawner_debug_confirmed(
                events.read_text(encoding="utf-8", errors="replace"),
                debug.read_text(encoding="utf-8", errors="replace"),
            )):
                self.staged.errors.append("Spawner did not confirm multi-instance mode. Check the active settings INI.")
        self.report = run._finish_run(self.staged, self.info, self.cursor, self.spec, require_capture=self.done)

    def summary(self):
        data = {"run_dir": str(self.folder), "restored": self.staged.restored}
        if self.info:
            data.update(pid=self.info.pid, hwnd=self.info.hwnd)
        if self.report:
            data["passed"] = self.report["passed"]
        return data


def remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("QA run timed out")
    return remaining
