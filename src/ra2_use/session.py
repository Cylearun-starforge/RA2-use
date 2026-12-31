"""Agent-side entry to a Session of a RA2-use QA run. Windows, standard library only.

A Session is a live one-to-one exchange with a QA build: the agent sends one
Action at a time and reads the logic frame it ran on, the result and the reason
of a failure. The channel is a named pipe on this machine, without
authentication, for one agent at a time. Nothing here starts a game: the
launcher starts the QA run, with `request_session(run_directory)` called before.

    from ra2_use.session import Session
    with Session(run_directory) as session:
        reply = session.action("select", "AMCV")   # {"status": "ok", "frame": 412, ...}
        session.wait(reply["frame"] + 30)
        session.screenshot("after_select")
        print(session.state()["state"]["money"])
        session.end()

From a shell, one request per invocation, the reply as JSON on stdout:

    ra2-use session --run <dir> action select AMCV
    ra2-use session --run <dir> key F9
    ra2-use session --run <dir> wait 500
    ra2-use session --run <dir> grid 60 70 4 [--type GAPOWR]
    ra2-use session --run <dir> state | screenshot <label> | end | leave
    ra2-use session --run <dir> summary
    ra2-use session --run <dir> export <new-dir> [--skip-failed]

Exit codes: 0 done, 1 the Action failed or the request was refused, 2 usage,
3 timeout, 4 the game is gone.

Nothing is retried. A request that times out is withdrawn: an Action that has
not run by then will not run later.
"""
import argparse
import ctypes
import json
import re
import sys
import time
from pathlib import Path

from . import evidence

PROTOCOL = 1
MAX_ACTIONS, MAX_FRAME = 512, 18000  # Plan limits

# Key names of the Plan format, shared with offline Verification in ra2_use.evidence.
KEYS = evidence.KEYS

# One printable ASCII token without `=`, quote and backslash.
_TOKEN = r"[!#-<>-\[\]-~]"
_VERB = re.compile(_TOKEN + "{1,15}")
_ARG = re.compile(_TOKEN + "{1,24}")


class SessionError(Exception):
    """The exchange broke: an unreadable reply or a dropped channel."""


class SessionTimeout(SessionError):
    """No reply in time. The request was withdrawn; nothing is retried."""


class GameExited(SessionError):
    """The game is gone: its end of the channel no longer exists."""


def request_session(folder):
    """Ask the QA build that will start on this run directory for a Session instead of a Plan."""
    (Path(folder) / "session.flag").touch()


def leave_game(folder):
    """Ask the game to exit (`stop.flag`), as the launcher does at the end of a Plan."""
    (Path(folder) / "stop.flag").touch()


def summary(folder):
    """The Session summary the game wrote into the Evidence directory when the Session ended."""
    return json.loads((Path(folder) / "session.json").read_text(encoding="utf-8"))


def records(folder):
    """The Actions that ran, in order, each with the frame it ran on and its result."""
    path = Path(folder) / "session.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _plan_form(record):
    """Why this Action cannot be written as a Plan line that means the same, or None."""
    return evidence.validate_action_tokens(record["verb"], record["arg"], record["x"], record["y"])


def export_plan(folder, out, *, skip_failed=False):
    """Write the Actions of a Session as a Plan: `plan.txt` and `scenario.json` in the new directory `out`.

    Each Action keeps the frame it actually ran on, counted from the start of the
    Session. The format is the one of a hand-written Plan. An `end` is added one
    frame after the last Action if the Session did not reach one. Returns the
    steps. Raises ValueError, and writes nothing, for a Session a Plan cannot
    hold: a failed Action (a Plan stops at the first failure; `skip_failed`
    leaves them out), more than 512 Actions, a frame beyond 18000, a repeated
    dump label, or numbers the Plan format would not keep.
    """
    folder, out = Path(folder), Path(out)
    lines, labels, last = [], set(), -1
    for record in records(folder):
        verb, at = record["verb"], record["at"]
        if record["status"] != "ok":
            if skip_failed:
                continue
            raise ValueError(f"Action {record['index']} ({verb}) failed: {record['reason']}. "
                             "A Plan stops at its first failure; export with skip_failed to leave it out.")
        problem = _plan_form(record)
        if problem:
            raise ValueError(f"Action {record['index']}: {problem}")
        if verb == "dump":
            if record["arg"].lower() in labels:
                raise ValueError(f"Action {record['index']}: dump label {record['arg']} is used twice")
            labels.add(record["arg"].lower())
        if not last < at <= MAX_FRAME:
            raise ValueError(f"Action {record['index']}: frame {at} after {last} does not fit a Plan")
        last = at
        lines.append(f"{at} {verb} {record['arg']} {record['x']} {record['y']}\n")
        if verb == "end":
            break
    else:
        if last + 1 > MAX_FRAME:
            raise ValueError("No frame left for the end of the Plan")
        lines.append(f"{last + 1} end - 0 0\n")
    if len(lines) > MAX_ACTIONS:
        raise ValueError(f"{len(lines)} Actions do not fit a Plan of {MAX_ACTIONS}")
    if (out / "plan.txt").exists() or (out / "scenario.json").exists():
        raise ValueError(f"{out} already holds a Plan")
    out.mkdir(parents=True, exist_ok=True)
    (out / "plan.txt").write_text("".join(lines), encoding="ascii")
    # The steps are read back from the saved Plan by the code Verification uses,
    # so the two files agree by construction.
    steps = list(evidence.recorded_steps(out))
    evidence.write_json(out / "scenario.json", {"steps": steps, "checks": []})
    return steps


# ---- The channel: a byte-mode named pipe, polled so that every wait has a timeout ----
_GENERIC_READ_WRITE = 0xC0000000
_OPEN_EXISTING = 3
_INVALID = ctypes.c_void_p(-1).value
_FILE_NOT_FOUND, _BROKEN_PIPE, _PIPE_BUSY, _NO_DATA, _NOT_CONNECTED = 2, 109, 231, 232, 233
_kernel32 = None


def _win():
    global _kernel32
    if _kernel32 is None:
        if sys.platform != "win32":
            raise SessionError("A Session needs Windows")
        from ctypes import wintypes as w
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = ctypes.c_void_p
        k.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.c_void_p]
        k.PeekNamedPipe.argtypes = [ctypes.c_void_p, ctypes.c_void_p, w.DWORD, ctypes.c_void_p,
                                    ctypes.POINTER(w.DWORD), ctypes.c_void_p]
        k.ReadFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD), ctypes.c_void_p]
        k.WriteFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD), ctypes.c_void_p]
        k.WaitNamedPipeW.argtypes = [w.LPCWSTR, w.DWORD]
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        _kernel32 = k
    return _kernel32


class Session:
    """One agent's end of the channel. Every request returns the reply as a dict.

    Every reply has `status` ("ok", "failed" or "refused"), `reason`, `frame`
    (the logic frame it was answered on; for an Action, the frame it ran on),
    `session` ("waiting", "playing" or "finished"), `result`, `singlePlayer`,
    `inputAllowed` and `panelDisabled`. An Action reply adds `ran`, the Action
    itself and, when it ran, `at` (frames since the Session started), `index` and
    its `trace` lines.
    """

    def __init__(self, folder, *, timeout=10.0):
        self.folder = Path(folder)
        self.timeout = timeout
        self._handle = None
        self._buffer = b""
        self._id = 0
        deadline = time.monotonic() + timeout
        ready = self.folder / "game.ready"
        while not (ready.is_file() and ready.stat().st_size):
            if time.monotonic() >= deadline:
                raise SessionTimeout(f"No game.ready in {self.folder}")
            time.sleep(.05)
        self.pid = int(ready.read_text(encoding="ascii").split()[1])
        self._name = rf"\\.\pipe\ra2use-session-{self.pid}"
        self._connect(deadline)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        """Leave the channel. An Action that has not run yet is withdrawn by the game."""
        if self._handle is not None:
            _win().CloseHandle(self._handle)
            self._handle = None
        self._buffer = b""

    # -- requests --
    def action(self, verb, arg="-", x=0, y=0, *, timeout=None):
        """Send one Action. Its kind is the executor's business: any verb of its table is carried."""
        if not (isinstance(verb, str) and _VERB.fullmatch(verb)):
            raise ValueError("verb must be one printable ASCII token of at most 15 characters")
        if not (isinstance(arg, str) and _ARG.fullmatch(arg)):
            raise ValueError("arg must be one printable ASCII token of at most 24 characters, '-' when unused")
        if any(type(v) is not int or not -2**31 <= v < 2**31 for v in (x, y)):
            raise ValueError("x and y must be 32-bit integers")
        return self._ask(f"action {verb} {arg} {x} {y}", timeout)

    def key(self, name, *, timeout=None):
        """A panel hotkey by the name the Plan format uses, for example F9."""
        if name not in KEYS:
            raise ValueError(f"Unknown key {name}")
        return self.action("key", name, KEYS[name], 0, timeout=timeout)

    def screenshot(self, label, *, timeout=None):
        """A state description in the Trace and a screenshot request under this label.

        The recorder of the QA run saves it as `step-<label>.png` in the Evidence
        directory; the reply names that path as `screenshot`. Use each label once.
        """
        if not evidence.valid_label(label):
            raise ValueError("A label is 1..24 of letters, digits, _ and - (not '-')")
        reply = self.action("dump", label, timeout=timeout)
        reply["screenshot"] = str(self.folder / f"step-{label}.png")
        return reply

    def end(self, *, timeout=None):
        """End the Session. The game writes the summary; ask it to exit with `leave_game`."""
        return self.action("end", timeout=timeout)

    def wait(self, frame, *, timeout=None):
        """Reply once the game has reached this logic frame."""
        if type(frame) is not int or not -2**31 <= frame < 2**31:
            raise ValueError("frame must be a 32-bit integer")
        return self._ask(f"wait {frame}", timeout)

    def state(self, *, timeout=None):
        """The structured state. `state` is the executor's state query (own units, money, selection,
        visible targets, sidebar offers); `panel` holds the view size and the host panel's fields and texts."""
        return self._ask("state", timeout)

    def grid(self, x, y, radius, building_type=None, *, timeout=None):
        """Query a square of visible terrain. An optional ready building adds placement checks."""
        if any(type(v) is not int or not 0 <= v <= 511 for v in (x, y)):
            raise ValueError("grid x and y must be integers in 0..511")
        if type(radius) is not int or not 1 <= radius <= 12:
            raise ValueError("grid radius must be an integer in 1..12")
        if building_type is not None and not evidence.valid_type_name(building_type):
            raise ValueError("grid type must be a building type ID of 1..24 characters")
        suffix = "" if building_type is None else f" {building_type}"
        return self._ask(f"grid {x} {y} {radius}{suffix}", timeout)

    # -- channel --
    def _connect(self, deadline):
        k = _win()
        while True:
            handle = k.CreateFileW(self._name, _GENERIC_READ_WRITE, 0, None, _OPEN_EXISTING, 0, None)
            if handle not in (None, _INVALID):
                self._handle = handle
                self._buffer = b""
                return
            error = ctypes.get_last_error()
            if error == _FILE_NOT_FOUND:
                raise GameExited(f"No game is listening on {self._name}")
            if error != _PIPE_BUSY:
                raise SessionError(f"Cannot open {self._name}: error {error}")
            if time.monotonic() >= deadline:
                raise SessionTimeout("The channel is busy: another agent is connected, or the game is not painting")
            time.sleep(.02)

    def _broken(self):
        self.close()
        k = _win()
        if not k.WaitNamedPipeW(self._name, 1) and ctypes.get_last_error() == _FILE_NOT_FOUND:
            return GameExited("The game is gone")
        return SessionError("The game dropped the channel")

    def _ask(self, text, timeout):
        from ctypes import wintypes as w
        k = _win()
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        if self._handle is None:
            self._connect(deadline)
        self._id += 1
        data = f"{self._id} {text}\n".encode("ascii")
        done = w.DWORD(0)
        if not k.WriteFile(self._handle, data, len(data), ctypes.byref(done), None) or done.value != len(data):
            raise self._broken()
        chunk = ctypes.create_string_buffer(65536)
        while True:
            line, newline, rest = self._buffer.partition(b"\n")
            if newline:
                self._buffer = rest
                try:
                    reply = json.loads(line.decode("utf-8", errors="replace"))
                    known = reply["protocol"] == PROTOCOL
                except (ValueError, KeyError, TypeError):
                    self.close()
                    raise SessionError("Unreadable reply") from None
                if not known:
                    self.close()
                    raise SessionError(f"The game speaks Session protocol {reply['protocol']}, expected {PROTOCOL}")
                if reply.get("id") != self._id:
                    continue
                for name in ("singlePlayer", "inputAllowed", "panelDisabled", "ran"):
                    if name in reply:
                        reply[name] = bool(reply[name])
                return reply
            available = w.DWORD(0)
            if not k.PeekNamedPipe(self._handle, None, 0, None, ctypes.byref(available), None):
                raise self._broken()
            if available.value:
                if not k.ReadFile(self._handle, chunk, len(chunk), ctypes.byref(done), None):
                    raise self._broken()
                self._buffer += chunk.raw[:done.value]
            elif time.monotonic() >= deadline:
                # Leaving the channel makes the game withdraw an Action that has not run.
                self.close()
                raise SessionTimeout(f"No reply to `{text}` in time. The request was withdrawn.")
            else:
                time.sleep(.005)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="ra2-use session", description="One Session request to a RA2-use QA run. The reply is JSON.")
    parser.add_argument("--run", type=Path, required=True, help="Run directory (Evidence directory) of the QA run")
    parser.add_argument("--timeout", type=float, default=10.0, help="Seconds to wait for the reply")
    commands = parser.add_subparsers(dest="command", required=True)
    action = commands.add_parser("action", help="Send one Action")
    action.add_argument("verb")
    action.add_argument("arg", nargs="?", default="-")
    action.add_argument("x", nargs="?", type=int, default=0)
    action.add_argument("y", nargs="?", type=int, default=0)
    commands.add_parser("key", help="Send a hotkey by name").add_argument("name")
    commands.add_parser("wait", help="Wait until a logic frame").add_argument("frame", type=int)
    commands.add_parser("state", help="Describe the state")
    grid = commands.add_parser("grid", help="Query local terrain and optional building placement")
    grid.add_argument("x", type=int)
    grid.add_argument("y", type=int)
    grid.add_argument("radius", type=int, help="Square radius in cells (1..12)")
    grid.add_argument("--type", dest="building_type", metavar="TYPE", help="Ready building type ID")
    commands.add_parser("screenshot", help="Describe the state in the Trace and request a screenshot").add_argument("label")
    commands.add_parser("end", help="End the Session")
    commands.add_parser("leave", help="Ask the game to exit")
    commands.add_parser("summary", help="Print the Session summary")
    export = commands.add_parser("export", help="Write the Session's Actions as a Plan into a new directory")
    export.add_argument("out", type=Path)
    export.add_argument("--skip-failed", action="store_true")
    args = parser.parse_args(argv)

    def show(data):
        print(json.dumps(data, ensure_ascii=False, indent=2))

    try:
        if args.command == "leave":
            leave_game(args.run)
            return 0
        if args.command == "summary":
            show(summary(args.run))
            return 0
        if args.command == "export":
            show(export_plan(args.run, args.out, skip_failed=args.skip_failed))
            return 0
        with Session(args.run, timeout=args.timeout) as session:
            if args.command == "action":
                reply = session.action(args.verb, args.arg, args.x, args.y)
            elif args.command == "key":
                reply = session.key(args.name)
            elif args.command == "wait":
                reply = session.wait(args.frame)
            elif args.command == "grid":
                reply = session.grid(args.x, args.y, args.radius, args.building_type)
            elif args.command == "screenshot":
                reply = session.screenshot(args.label)
            elif args.command == "end":
                reply = session.end()
            else:
                reply = session.state()
        show(reply)
        return 0 if reply["status"] == "ok" else 1
    except SessionTimeout as e:
        print(e, file=sys.stderr)
        return 3
    except GameExited as e:
        print(e, file=sys.stderr)
        return 4
    except (SessionError, ValueError, KeyError, OSError) as e:
        print(e, file=sys.stderr)
        return 1
