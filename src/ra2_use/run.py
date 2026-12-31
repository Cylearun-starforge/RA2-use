"""Standalone single-player QA runner for RA2-use (Python 3.10, standard library only).

Stages `out/host/RA2Use.dll` and temporary single-player skirmish settings into a
QA game copy, launches `Syringe.exe "gamemd.exe" -SPAWN ...` without taking OS
foreground focus (`window.launch`), positions the game window via
`window.place`, records video and snapshots via `out/recorder.exe`, runs
either a compiled Plan (`--plan`) or a live interactive Session (`--session` /
`live_session`), and restores spawn.ini, ddraw.ini and previous logs on exit.
The launcher verifies original INI bytes by SHA-256 and removes its temporary Control DLL.
"""

import argparse
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from datetime import datetime
from pathlib import Path

from . import display, evidence, preflight, session, window
from .exclusive import exclusive_run
from .game_process import GameProcess
from .staging import DEFAULT_HOST_DLL, StagedGame

DEFAULT_RUNS_ROOT = evidence.ROOT / "out/runs"


def compile_plan(spec: dict) -> str:
    """Compile a scenario dict's `steps` into `plan.txt` text."""
    steps = spec.get("steps")
    if not isinstance(steps, list) or not (1 <= len(steps) <= session.MAX_ACTIONS):
        raise ValueError("steps must contain 1..512 Actions")
    lines = []
    dump_labels = set()
    last_at = -1

    for idx, step in enumerate(steps):
        try:
            at, op, arg, x, y = evidence.tokens_from_step(step, strict_bounds=True)
        except ValueError as exc:
            raise ValueError(f"Step {idx}: {exc}") from None
        if type(at) is not int or not (0 <= at <= session.MAX_FRAME):
            raise ValueError(f"Step {idx}: frame {at} outside 0..18000")
        if at <= last_at:
            raise ValueError(f"Step {idx}: frame {at} is not strictly greater than {last_at}")
        last_at = at
        if op == "end" and idx != len(steps) - 1:
            raise ValueError("end may appear only as the last step")
        if op == "dump":
            low = arg.lower()
            if low in dump_labels:
                raise ValueError(f"Duplicate dump label: {arg}")
            dump_labels.add(low)
        lines.append(f"{at} {op} {arg} {x} {y}\n")

    if steps[-1][1] != "end":
        raise ValueError("Last step must be end")
    return "".join(lines)


def _choose_on_screen_position(
    hwnd: int, requested_xy: tuple[int, int] | Callable[[int], tuple[int, int]] | None
) -> tuple[int, int]:
    if callable(requested_xy):
        return requested_xy(hwnd)
    if requested_xy is not None:
        return requested_xy
    st = window.window_state(hwnd)
    vx, vy, vw, vh = window.virtual_screen()
    # Place unobtrusively near bottom-right of virtual desktop while staying 100% on screen.
    x = max(vx, vx + vw - st["width"] - 40)
    y = max(vy, vy + vh - st["height"] - 60)
    return (x, y)


def _wait_for_nonempty(path: Path, child: subprocess.Popen, deadline: float, label: str, on_wait=None) -> str:
    while time.monotonic() < deadline:
        if path.is_file() and path.stat().st_size > 0:
            text = path.read_text(encoding="utf-8", errors="replace").strip()
            if text:
                return text
        code = child.poll()
        if code is not None:
            raise RuntimeError(f"Process exited (code {code}) before {label}")
        if on_wait:
            on_wait()
        time.sleep(0.05)
    raise TimeoutError(f"Timed out waiting for {label} in {path.parent}")


class LiveRunInfo:
    def __init__(self, run_dir: Path, hwnd: int, pid: int, window_layout: dict, launcher, deadline: float):
        self.run_dir = run_dir
        self.hwnd = hwnd
        self.pid = pid
        self.running_pid = None
        self.window_layout = window_layout
        self.launcher = launcher
        self.deadline = deadline
        self.foreground_samples: list[bool] = []
        self.errors: list[str] = []
        self.report: dict | None = None

    def wait_for_result(self, mode: str) -> None:
        result = self.run_dir / "result.txt"
        while time.monotonic() < self.deadline:
            self.sample_window()
            code = self.launcher.poll()
            if result.is_file() and result.stat().st_size:
                return
            if code is not None:
                self.errors.append(f"Launcher exited ({code}) before {mode} result.txt")
                return
            time.sleep(0.15)
        self.errors.append(f"Timed out waiting for {mode} result.txt")

    def sample_window(self) -> dict | None:
        try:
            st = window.window_state(self.hwnd)
            self.foreground_samples.append(bool(st["foreground"]))
            return st
        except OSError:
            return None


def syringe_command_line(syringe: Path, launch_args: tuple[str, ...] = ()) -> str:
    """Raw Win32 command line for Syringe.exe; `"gamemd.exe"` MUST stay quoted in lpCommandLine."""
    args = ["-SPAWN", "-CD", "-SPEEDCONTROL", "-LOG"]
    if (syringe.parent / "Resources/clienticon.ico").is_file():
        args.extend(("-icon", "Resources/clienticon.ico"))
    return f'"{syringe}" "gamemd.exe" ' + subprocess.list2cmdline([*args, *launch_args])


def _stop_child(staged, child, flag, timeout):
    try:
        if flag:
            (staged.run_dir / flag).touch()
            return child.wait(timeout=timeout)
        if child.poll() is not None:
            return child.wait(timeout=5)
    except (OSError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        if isinstance(exc, KeyboardInterrupt):
            staged.interrupted = True
        staged.errors.append(f"Failed to stop via {flag}: {exc}")
    try:
        child.kill()
        return child.wait(timeout=5)
    except (OSError, subprocess.SubprocessError) as exc:
        staged.errors.append(f"Cannot terminate child process: {exc}")
        return child.poll()


def _stop_recorder(staged, recorder):
    try:
        time.sleep(0.25)  # Allow the last screenshot request to flush.
    finally:
        code = _stop_child(staged, recorder, "recording.stop", 15)
        if code != 0:
            staged.errors.append(f"Recorder exited with code {code}")


def _stop_launcher(staged, launcher, game):
    try:
        code = _stop_child(staged, launcher, "stop.flag" if game.pid is not None else None, 30)
        if code is not None:
            staged.launcher_exit = code & 0xFFFFFFFF
    finally:
        try:
            staged.forced_shutdown = game.stop()
            if staged.forced_shutdown:
                staged.errors.append("gamemd.exe did not exit in time and required forced termination")
        except OSError as exc:
            staged.errors.append(f"Cannot stop gamemd.exe: {exc}")


@contextmanager
def _active_game(
    staged: StagedGame,
    *,
    cursor: window.CursorClipGuard,
    timeout: int = 180,
    place_xy: tuple[int, int] | Callable[[int], tuple[int, int]] | None = (40, 40),
    restore_focus: bool = True,
    extra_env: dict[str, str] | None = None,
    launch_args: tuple[str, ...] = (),
    on_startup=None,
):
    if not evidence.RECORDER.is_file():
        raise FileNotFoundError(f"Recorder binary missing: {evidence.RECORDER}")

    run_dir = staged.run_dir
    syringe = staged.game_dir / "Syringe.exe"
    cmd = syringe_command_line(syringe, launch_args)
    env = dict(os.environ)
    env["COMMANDLINK_QA_RUN"] = str(run_dir)
    if not restore_focus:
        env.pop("RA2USE_RESTORE_HWND", None)
    elif "RA2USE_RESTORE_HWND" not in (extra_env or {}) and "RA2USE_RESTORE_HWND" not in env:
        prev_hwnd = window.foreground_window()
        if prev_hwnd > 0:
            env["RA2USE_RESTORE_HWND"] = str(prev_hwnd)
    if extra_env:
        env.update(extra_env)

    deadline = time.monotonic() + timeout
    with ExitStack() as cleanup:
        game = GameProcess(staged.game_dir / "gamemd.exe")
        launcher = window.launch(cmd, executable=str(syringe), cwd=str(staged.game_dir), env=env)
        # The monitor must detach before closing the handle it uses to check liveness.
        cleanup.callback(game.close)
        cleanup.callback(cursor.stop_startup)
        cleanup.callback(_stop_launcher, staged, launcher, game)

        def watch_startup():
            game.discover(launcher)
            cursor.observe_startup(game.running_pid)
            if on_startup is not None:
                on_startup(game.running_pid)

        ready_text = _wait_for_nonempty(
            run_dir / "game.ready", launcher, deadline, "game.ready", on_wait=watch_startup,
        )
        hwnd, pid = map(int, ready_text.split())
        if not 0 < hwnd <= 0xFFFFFFFF or window.owner(hwnd) != pid or not game.acquire(launcher, pid):
            raise ValueError("game.ready does not identify this launcher's gamemd.exe window")
        if on_startup is not None:
            on_startup(game.running_pid)
        cursor.observe(hwnd, pid)

        before_state = window.window_state(hwnd)
        target_x, target_y = _choose_on_screen_position(hwnd, place_xy)
        after_state = before_state
        place_error = None
        if before_state["visible"] and not before_state["minimized"]:
            try:
                after_state = window.place(hwnd, pid, target_x, target_y)
            except (ValueError, OSError) as exc:
                place_error = str(exc)
            cursor.observe(hwnd, pid)

        layout = {
            "requested": {"x": target_x, "y": target_y},
            "before_place": before_state,
            "after_place": after_state,
            "place_error": place_error,
        }
        info = LiveRunInfo(run_dir, hwnd, pid, layout, launcher, deadline)
        info.running_pid = game.running_pid
        info.foreground_samples.append(bool(before_state["foreground"]))
        info.foreground_samples.append(bool(after_state["foreground"]))
        yield info


@contextmanager
def _recording(staged, info, *, on_wait=None):
    run_dir, deadline = staged.run_dir, info.deadline
    with ExitStack() as cleanup:
        rec_log_file = cleanup.enter_context((run_dir / "recorder.log").open("wb"))
        rec_timeout = max(30, int(deadline - time.monotonic()) + 15)
        recorder = subprocess.Popen(
            [str(evidence.RECORDER), str(info.hwnd), str(info.pid), str(run_dir), str(rec_timeout)],
            stdout=rec_log_file,
            stderr=subprocess.STDOUT,
        )
        cleanup.callback(_stop_recorder, staged, recorder)
        _wait_for_nonempty(
            run_dir / "recording.ready", recorder, min(deadline, time.monotonic() + 20), "recording.ready",
            on_wait=on_wait,
        )
        yield recorder


def _finalize_report(
    run_dir: Path,
    staged: StagedGame,
    info: LiveRunInfo | None,
    *,
    checks: list[dict],
    cursor_clip: dict,
    mode: str | None = None,
    extra_fields: dict | None = None,
    require_capture: bool = False,
) -> dict:
    if info is not None and info.errors:
        staged.errors.extend(info.errors)
    if not staged.restored and not any(
        "restore" in e.lower() or "leftover" in e.lower() for e in staged.errors
    ):
        staged.errors.append("Game directory was not cleanly restored")

    frames = 0
    black_video = False
    if (run_dir / "game.mp4").is_file():
        try:
            frames, black_video = evidence._decode_video(run_dir)
            if black_video:
                staged.errors.append("Black video. Check the display power state and game renderer.")
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            staged.errors.append(f"Cannot decode game.mp4: {exc}")
    capture = None
    try:
        capture = evidence.capture_liveness(run_dir, decoded_count=frames)
        if require_capture and (capture is None or "nonblack" not in capture):
            staged.errors.append("Expected capture.json with nonblack count. Use the recorder from the same release.")
        if capture and capture.get("sample_mismatch"):
            staged.errors.append("capture.json sample count does not match the decoded video")
    except (ValueError, OSError) as exc:
        staged.errors.append(str(exc))

    result_path = run_dir / "result.txt"
    result_text = (
        result_path.read_text(encoding="utf-8", errors="replace").strip() if result_path.is_file() else ""
    )
    if not result_text and not any("result.txt" in e for e in staged.errors):
        staged.errors.append("Missing result.txt")

    scenario_passed = (
        result_text == "complete"
        and staged.restored
        and not staged.errors
        and all(c["passed"] for c in checks)
        and frames > 0
        and (capture is None or capture["live"])
    )

    report = {"run": run_dir.name}
    if black_video:
        report["black_video"] = True
    if mode is not None:
        report["mode"] = mode
    report.update(
        {
            "host_dll_sha256": staged.host_dll_sha256,
            "original_spawn_sha256": staged.original_spawn_sha256,
            "original_ddraw_sha256": staged.original_ddraw_sha256,
            "restored": staged.restored,
            "errors": list(staged.errors),
            "result": result_text,
            "decoded_frames": frames,
            "checks": checks,
        }
    )
    if extra_fields:
        report.update(extra_fields)
    if staged.forced_shutdown:
        report["forced_shutdown"] = True
    report["scenario_passed"] = scenario_passed
    report["launcher_exit"] = getattr(staged, "launcher_exit", None)
    if capture is not None:
        report["capture"] = capture
    if info is not None:
        report["window"] = {
            **info.window_layout,
            "foreground_samples": len(info.foreground_samples),
            "ever_foreground": any(info.foreground_samples),
        }
    if cursor_clip:
        report.setdefault("window", {})["cursor_clip"] = cursor_clip

    evidence.assess_exit(run_dir, report)
    evidence.write_json(run_dir / "report.json", report)
    evidence.render_report(run_dir)
    if info is not None:
        info.report = report
    return report


def make_run_dir(runs_root: Path = DEFAULT_RUNS_ROOT, prefix: str = "") -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    name = f"{prefix}-{stamp}" if prefix else stamp
    folder = Path(runs_root).resolve() / name
    folder.mkdir(parents=True, exist_ok=False)
    return folder


def _fresh_directory(run_dir: Path | None, game_dir: Path, prefix="") -> Path:
    if run_dir is None:
        return make_run_dir(prefix=prefix)
    folder = Path(run_dir).resolve()
    if folder.is_relative_to(Path(game_dir).resolve()):
        raise ValueError("Choose an Evidence directory outside the game directory")
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        raise ValueError(f"Evidence directory must be empty: {folder}")
    return folder


def run_plan(
    spec_or_path: dict | Path,
    *,
    game_dir: Path,
    run_dir: Path | None = None,
    host_dll: Path = DEFAULT_HOST_DLL,
    timeout: int = 180,
    place_xy: tuple[int, int] | None = (40, 40),
    game_speed: int = 4,
    unit_count: int = 6,
    restore_focus: bool = True,
    extra_env: dict[str, str] | None = None,
    launch_args: tuple[str, ...] = (),
    keep_display_on: bool = False,
) -> tuple[Path, dict]:
    """Execute a complete single-player Plan QA run and build its offline Evidence report."""
    if isinstance(spec_or_path, dict):
        spec = spec_or_path
    else:
        spec = json.loads(Path(spec_or_path).read_text(encoding="utf-8"))

    plan_text = compile_plan(spec)
    run_dir = _fresh_directory(run_dir, game_dir)

    staged = StagedGame(
        game_dir=game_dir,
        host_dll=host_dll,
        run_dir=run_dir,
        game_speed=game_speed,
        unit_count=unit_count,
        player_side=spec.get("playerSide"),
    )
    with _qa_run(
        staged,
        spec=spec,
        plan_text=plan_text,
        keep_display_on=keep_display_on,
        timeout=timeout,
        place_xy=place_xy,
        restore_focus=restore_focus,
        extra_env=extra_env,
        launch_args=launch_args,
    ) as info:
        info.wait_for_result("Plan")
    return run_dir, info.report


@contextmanager
def live_session(
    *,
    game_dir: Path,
    run_dir: Path | None = None,
    host_dll: Path = DEFAULT_HOST_DLL,
    timeout: int = 240,
    place_xy: tuple[int, int] | None = (40, 40),
    game_speed: int = 4,
    unit_count: int = 6,
    player_side: int | None = None,
    restore_focus: bool = True,
    extra_env: dict[str, str] | None = None,
    launch_args: tuple[str, ...] = (),
    keep_display_on: bool = False,
):
    """Context manager that starts a live Session QA run and yields `LiveRunInfo`."""
    run_dir = _fresh_directory(run_dir, game_dir, prefix="session")

    staged = StagedGame(
        game_dir=game_dir,
        host_dll=host_dll,
        run_dir=run_dir,
        game_speed=game_speed,
        unit_count=unit_count,
        player_side=player_side,
    )
    with _qa_run(
        staged,
        keep_display_on=keep_display_on,
        timeout=timeout,
        place_xy=place_xy,
        restore_focus=restore_focus,
        extra_env=extra_env,
        launch_args=launch_args,
    ) as info:
        yield info


def _prepare_run(folder, spec, plan_text):
    if spec is None:
        session.request_session(folder)
    else:
        evidence.write_json(folder / "scenario.json", spec)
        (folder / "plan.txt").write_text(plan_text, encoding="ascii")


def _finish_run(staged, info, cursor, spec, *, require_capture=False):
    if staged.host_dll_sha256 is None:
        return None
    checks, summary = [], None
    try:
        if spec is None:
            checks, summary = _session_checks(staged.run_dir)
        else:
            checks = evidence.evaluate(staged.run_dir, spec, save=True)
    except (ValueError, KeyError, IndexError, TypeError, OSError) as exc:
        staged.errors.append(f"Incomplete Evidence: {exc}")
    return _finalize_report(
        staged.run_dir, staged, info, checks=checks, cursor_clip=cursor.trace,
        require_capture=require_capture,
        mode="session" if spec is None else None, extra_fields={"session": summary} if spec is None else None,
    )


@contextmanager
def _qa_run(staged: StagedGame, *, spec=None, plan_text=None, keep_display_on=False, **options):
    """Finish both Plan and Session Evidence after cleanup, including interrupted starts."""
    info = None
    cursor = window.CursorClipGuard()
    try:
        with exclusive_run():
            _prepare_run(staged.run_dir, spec, plan_text)
            with staged, display.keep_on(keep_display_on), cursor, _active_game(staged, cursor=cursor, **options) as info:
                with _recording(staged, info):
                    (staged.run_dir / "play.flag").touch()
                    info.sample_window()
                    yield info
    except BaseException as exc:
        staged.errors.append(f"{type(exc).__name__}: {exc}")
        raise
    finally:
        _finish_run(staged, info, cursor, spec)


def _session_checks(run_dir: Path):
    # Build a synthetic scenario summary from the ok Actions for the HTML report viewer.
    ok_steps = []
    for rec in session.records(run_dir):
        if rec.get("status") != "ok":
            continue
        verb, at, arg, x, y = rec["verb"], rec["at"], rec["arg"], rec["x"], rec["y"]
        if evidence.validate_action_tokens(verb, arg, x, y) is None:
            ok_steps.append(evidence.step_from_tokens(at, verb, arg, x, y))

    lines = (run_dir / "events.log").read_text(encoding="utf-8", errors="replace").splitlines()
    evidence.write_events(run_dir, lines)
    sess_summary = session.summary(run_dir) if (run_dir / "session.json").is_file() else None
    checks = [
        {
            "name": "会话摘要完整",
            "hits": 1 if sess_summary else 0,
            "passed": sess_summary is not None and sess_summary.get("result") == "complete",
        },
    ]
    dumps = [s[2] for s in ok_steps if s[1] == "dump"]
    checks.extend(evidence.check_snapshots(run_dir, dumps))

    return checks, sess_summary


def doctor_main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="ra2-use doctor", description="Inspect a Target mod without staging."
    )
    parser.add_argument("--game", type=Path, default=os.environ.get("RA2_USE_GAME"))
    parser.add_argument("--dll", type=Path, default=DEFAULT_HOST_DLL)
    args = parser.parse_args(argv)
    if args.game is None:
        parser.error("--game or RA2_USE_GAME is required")
    report = preflight.Inspection(args.game.resolve(), args.dll.resolve(), evidence.RECORDER).report
    report["display"] = display.status()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if report["errors"] else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="ra2-use run", description=__doc__)
    env_game = os.environ.get("RA2_USE_GAME")
    parser.add_argument(
        "--game",
        type=Path,
        default=Path(env_game) if env_game else None,
        help="Path to the QA game directory (defaults to RA2_USE_GAME)",
    )
    parser.add_argument("--dll", type=Path, default=DEFAULT_HOST_DLL, help="Path to RA2Use.dll")
    parser.add_argument(
        "--out", type=Path, default=None, help="Fresh, empty Evidence directory outside the game directory"
    )
    parser.add_argument("--game-speed", type=int, default=4, help="Temporary GameSpeed")
    parser.add_argument("--unit-count", type=int, default=6, help="Temporary UnitCount")
    parser.add_argument(
        "--launch-arg",
        action="append",
        default=[],
        help="Repeat to append arguments, e.g. --launch-arg=-b=48",
    )
    parser.add_argument("--timeout", type=int, default=180, help="Run timeout in seconds")
    parser.add_argument("--keep-display-on", action="store_true", help="Ask Windows to keep the display on during QA")
    parser.add_argument("--place-x", type=int, default=40, help="Window X position")
    parser.add_argument("--place-y", type=int, default=40, help="Window Y position")
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--plan", type=Path, help="Run a scenario.json Plan")
    modes.add_argument("--session", action="store_true", help="Run a live Session until result.txt appears")
    args = parser.parse_args(argv)
    if args.game is None:
        parser.error("--game or RA2_USE_GAME is required")

    if args.out is None:
        args.out = make_run_dir(prefix="session" if args.session else "")
    try:
        return _run_cli(args)
    except KeyboardInterrupt:
        print(f"Interrupted (Evidence directory {args.out})", file=sys.stderr)
        return 130
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"{exc} (Evidence directory {args.out})", file=sys.stderr)
        return 1


def _run_cli(args):
    options = dict(
        game_dir=args.game,
        run_dir=args.out,
        host_dll=args.dll,
        game_speed=args.game_speed,
        unit_count=args.unit_count,
        launch_args=tuple(args.launch_arg),
        keep_display_on=args.keep_display_on,
        timeout=args.timeout,
        place_xy=(args.place_x, args.place_y),
    )
    if args.plan:
        folder, report = run_plan(args.plan, **options)
        if evidence.expected_teardown(report):
            # Keep the unabridged exit record in report.json and the Python API.
            details = {"engine_exit", "launcher_exit", "known_exit_issue", "expected_teardown", "clean_exit"}
            report = {key: value for key, value in report.items() if key not in details}
        print(
            json.dumps(
                {"run_dir": str(folder), "passed": report["passed"], "report": report},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if report["passed"] else 1

    with live_session(**options) as info:
        print(
            json.dumps(
                {"status": "session_ready", "run_dir": str(info.run_dir), "hwnd": info.hwnd, "pid": info.pid}
            ),
            flush=True,
        )
        info.wait_for_result("Session")
    report = info.report or {}
    return 0 if report.get("passed") else 2 if report.get("scenario_passed") else 1
