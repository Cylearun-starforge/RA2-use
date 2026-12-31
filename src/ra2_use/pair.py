"""Coordinate two preconfigured single-player QA copies under one machine-wide lock."""

import argparse
import csv
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

from . import display, evidence, preflight, run
from .pair_check import check_pair
from .pair_memory import MemoryGuard
from .parallel import ParallelGame, remaining, upper_left
from .staging import DEFAULT_HOST_DLL, StagedGame


def _preflight(args):
    check_pair(args.game, args.second_game, args.out, second_ini=args.second_ini)
    for game in (args.game, args.second_game):
        checked = preflight.Inspection(game.resolve(), args.dll.resolve(), evidence.RECORDER)
        if checked.report["errors"]:
            raise ValueError("\n".join(checked.report["errors"]))


def _game(args, index):
    name = ("first", "second")[index]
    spec = plan = None
    if args.plans:
        spec = json.loads(args.plans[index].read_text(encoding="utf-8"))
        if not isinstance(spec, dict):
            raise ValueError(f"{name} Plan must be a JSON object")
        plan = run.compile_plan(spec)
    staged = StagedGame(
        game_dir=(args.game, args.second_game)[index], run_dir=args.out.resolve() / name,
        host_dll=args.dll, player_side=spec.get("playerSide") if spec else None,
    )
    return ParallelGame(
        name, staged, spec=spec, plan=plan, index=index, multi=bool(index),
        affinity=args.second_affinity if index else None, place_xy=None if index else upper_left,
    )


def _owned_only(games):
    """Reject a third launch, including an unexpected process with a familiar name."""
    expected = {}
    for game in games:
        game.check_alive(background=True)
        expected[game.info.pid] = "gamemd.exe"
        expected[game.info.launcher.pid] = "syringe.exe"
        if game.recorder:
            expected[game.recorder.pid] = evidence.RECORDER.name.lower()
    actual = {pid: name.lower() for pid, name in preflight.qa_processes(evidence.RECORDER).items()}
    if actual != expected:
        raise RuntimeError("Unexpected game, launcher or recorder process during pair startup")


def _play(games, memory, deadline):
    first, second = games
    memory.before_launch(0)
    first.start(memory, deadline)
    _owned_only([first])
    memory.before_launch(1)
    second.start(memory, deadline, first)
    if first.info.pid == second.info.pid or first.info.hwnd == second.info.hwnd:
        raise RuntimeError("Both games reported the same process or window")
    # Avoid recording the entire second loading screen in the first video.
    for game in games:
        memory.check()
        game.record(memory)
    _owned_only(games)
    for game in games:
        game.check_alive(background=True)
    memory.check()
    remaining(deadline)
    for game in games:
        (game.folder / "play.flag").touch()
    if first.spec is None:
        # A Session poll can observe WAITING before the engine consumes play.flag.
        while not all(game.playing() for game in games):
            remaining(deadline)
            memory.check()
            for game in games:
                game.check_alive()
            time.sleep(0.05)
    ready = {game.name: {"run_dir": str(game.folder), "pid": game.info.pid, "hwnd": game.info.hwnd}
             for game in games}
    print(json.dumps({"status": "pair_ready", **ready}), flush=True)
    # Recorder flushing and engine shutdown can each take seconds. Keep sampling
    # the other copy and stop its recorder as soon as it reports a result.
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="pair-close") as pool:
        closing = {}
        try:
            while len(closing) < len(games):
                remaining(deadline)
                memory.check()
                for game in games:
                    if game not in closing:
                        game.poll()
                        if game.done:
                            closing[game] = pool.submit(game.close)
                if len(closing) < len(games):
                    time.sleep(0.1)
        finally:
            for game in games:
                if game not in closing:
                    closing[game] = pool.submit(game.close)
            for task in closing.values():
                task.result()


def _coordinate(args):
    games = [_game(args, index) for index in range(2)]
    memory = MemoryGuard()
    with run.exclusive_run():
        _preflight(args)
        memory.before_launch(0)
        args.out.mkdir(parents=True, exist_ok=True)
        summary = {"status": "pair_finished", "mode": "plans" if args.plans else "session"}
        try:
            with ExitStack() as cleanup:
                for game in games:
                    cleanup.callback(game.close)
                    game.folder.mkdir()
                    game.prepare()
                cleanup.enter_context(display.keep_on(args.keep_display_on))
                _play(games, memory, time.monotonic() + args.timeout)
        except BaseException as exc:
            summary["error"] = f"{type(exc).__name__}: {exc}"
            for game in games:
                if not game.done:
                    game.staged.errors.append(summary["error"])
            raise
        finally:
            # Both process handles are closed and both installations restored before decoding.
            for game in games:
                try:
                    game.finish()
                except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
                    summary.setdefault("errors", []).append(f"{game.name} report: {exc}")
                summary[game.name] = game.summary()
            summary["memory"] = memory.summary()
            summary["passed"] = (
                "error" not in summary and "errors" not in summary
                and all(game.done and game.report and game.report["passed"] for game in games)
            )
            evidence.write_json(args.out / "pair.json", summary)
        print(json.dumps(summary), flush=True)
        return 0 if summary["passed"] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog="ra2-use pair", description=__doc__)
    parser.add_argument("--game", type=Path, required=True, help="First independent QA copy")
    parser.add_argument("--second-game", type=Path, required=True, help="Second copy with multi-instance support")
    parser.add_argument("--second-ini", default="RA2MD.ini", help="Active settings filename in the second copy")
    parser.add_argument("--second-affinity", type=int, help="Optional one-CPU Ares bit mask for the second copy")
    parser.add_argument("--keep-display-on", action="store_true", help="Ask Windows to keep the display on during QA")
    parser.add_argument("--out", type=Path, required=True, help="New Evidence root outside both copies")
    parser.add_argument("--dll", type=Path, default=DEFAULT_HOST_DLL)
    parser.add_argument("--timeout", type=int, default=600, help="Shared deadline, including startup (seconds)")
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--check", action="store_true", help="Inspect both copies without staging or starting them")
    modes.add_argument("--session", action="store_true", help="Start two interactive Sessions")
    modes.add_argument("--plans", type=Path, nargs=2, metavar=("FIRST", "SECOND"), help="Replay two Plans")
    args = parser.parse_args(argv)
    if args.timeout < 1:
        parser.error("--timeout must be positive")
    mask = args.second_affinity
    if mask is not None and (mask <= 0 or mask.bit_count() != 1 or mask.bit_length() > min(os.cpu_count() or 1, 32)):
        parser.error("--second-affinity must select one logical processor using a 32-bit mask")
    try:
        if args.check:
            _preflight(args)
            memory = MemoryGuard()
            memory.before_launch(0)
            print(json.dumps({"status": "pair_compatible", "check": "preflight",
                              "memory": memory.summary(), "display": display.status()}))
            return 0
        return _coordinate(args)
    except KeyboardInterrupt:
        print("Pair interrupted", file=sys.stderr)
        return 130
    except (ValueError, TypeError, KeyError, OSError, RuntimeError, csv.Error, subprocess.SubprocessError) as exc:
        print(f"Pair: {exc}", file=sys.stderr)
        return 1
