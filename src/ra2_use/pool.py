"""Submit one single-player QA run to a shared pool of independent local game copies."""

import argparse
import csv
import json
import os
import sqlite3
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

from . import (
    display,
    evidence,
    exclusive,
    game_process,
    pool_capacity,
    pool_process,
    pool_queue,
    preflight,
    run,
)
from .pair_memory import MemoryGuard
from .parallel import ParallelGame, remaining, upper_left
from .pool_config import (
    PendingRestore,
    PoolConfig,
    Slot,
    check_output,
    check_slot,
    ensure_restored,
    load_config,
)
from .staging import DEFAULT_HOST_DLL, StagedGame


def _emit(status, **data):
    print(json.dumps({"status": status, **data}, ensure_ascii=False), flush=True)


def _inspect(slot: Slot, dll: Path):
    check_slot(slot)
    checked = preflight.Inspection(slot.game, dll.resolve(), evidence.RECORDER, check_processes=False)
    if checked.report["errors"]:
        raise ValueError("\n".join(checked.report["errors"]))


def _status(config: PoolConfig, args):
    roster = pool_queue.snapshot(config)
    occupied = {row["slot"]: row for row in roster.active}
    capacity = pool_capacity.sample().as_dict(config.max_cpu_percent)
    blockers = list(capacity["blockers"])
    if not occupied and exclusive.exists(exclusive.RUN_LOCK):
        blockers.append("exclusive_busy")
    if len(occupied) >= config.max_parallel:
        blockers.append("max_parallel")
    for phase in ("starting", "closing"):
        if any(row["phase"] == phase for row in roster.active):
            blockers.append(phase)
    if not occupied or all(row["phase"] == "running" for row in roster.active):
        if pool_process.unexpected(roster.registered, evidence.RECORDER):
            blockers.append("external_process")
    check = args.action == "check"
    if check and occupied:
        blockers.append("pool_in_use")
    slots = []
    for slot in config.slots:
        row = occupied.get(slot.name)
        state = {"name": slot.name, "state": row["phase"] if row else "idle"}
        if row:
            state["owner_pid"] = row["owner"]
        else:
            try:
                if check:
                    _inspect(slot, args.dll)
                else:
                    ensure_restored(slot)
            except (OSError, ValueError) as exc:
                state.update(state="needs_restore" if isinstance(exc, PendingRestore) else "invalid", error=str(exc))
                if check and "invalid_slot" not in blockers:
                    blockers.append("invalid_slot")
        slots.append(state)
    if not any(s["state"] == "idle" for s in slots) and len(occupied) < config.max_parallel:
        blockers.append("no_clean_slot")
    queue = [{"owner_pid": row["owner"], "slot": row["wanted"],
              "wait_seconds": max(0, int(time.time() - row["queued"]))} for row in roster.waiting]
    status = "pool_status"
    if check:
        status = "pool_unavailable" if blockers else "pool_compatible"
    _emit(status, max_parallel=config.max_parallel, active_count=len(occupied), queued_count=len(queue),
          slots=slots, queue=queue, blockers=blockers, capacity=capacity, display=display.status())
    return int(check and bool(blockers))


def _reserve(job, args, out, capacity):
    """No launch attempts here. Skip a dirty copy only for unpinned requests."""
    while True:
        blockers = job.claim(capacity.blockers(job.config.max_cpu_percent))
        if blockers:
            return blockers
        if load_config(job.config.path) != job.config or check_output(job.config, args.out) != out:
            raise ValueError("Pool configuration or Evidence path changed while waiting")
        try:
            _inspect(job.slot, args.dll)
        except PendingRestore:
            if args.slot or len(job.skipped) + 1 == len(job.config.slots):
                raise
            job.skipped.append(job.slot.name)
            job.retry()
            continue
        # A sibling might have finished between reservation and the disk checks.
        roster = pool_queue.snapshot(job.config)
        if pool_process.unexpected(roster.registered, evidence.RECORDER):
            job.retry()
            return ["external_process"]
        return []


def _admit(job, args, out, started):
    """Sample outside the database transaction. Only the next eligible caller checks processes."""
    deadline = started + args.queue_timeout if args.queue_timeout else None
    last = None
    blockers = ["deadline"]
    while True:
        capacity = pool_capacity.sample()
        if deadline and time.monotonic() >= deadline:
            break
        blockers = _reserve(job, args, out, capacity)
        if not blockers:
            # A scan of a full copy and the process list can outlive the first sample.
            capacity = pool_capacity.sample()
            blockers = capacity.blockers(job.config.max_cpu_percent)
            if blockers:
                job.retry()
        if deadline and time.monotonic() >= deadline:
            break
        if not blockers:
            return capacity
        if deadline is None:
            break
        if last != (job.position, blockers):
            _emit("pool_waiting", position=job.position, blockers=blockers,
                  capacity=capacity.as_dict(job.config.max_cpu_percent))
            last = job.position, blockers
        time.sleep(min(0.5, max(0, deadline - time.monotonic())))
        if time.monotonic() >= deadline:
            break
    _emit("pool_timeout", blockers=blockers or ["deadline"], position=job.position)
    return None


def _recorder(pid):
    try:
        identity = game_process.live_identity(pid)
    except OSError:
        return False
    return identity and identity[0] in ("recorder.exe", evidence.RECORDER.name.lower())


def _check_processes_before_play(job, children, game, memory, deadline):
    # A sibling can finish while this process loads. Its offline video decoder
    # runs under the recorder filename, with a different PID, until it releases
    # the closing slot. Never whitelist that name or an unverified PID.
    retried = False
    while True:
        roster = pool_queue.snapshot(job.config)
        foreign = pool_process.unexpected(roster.registered + children, evidence.RECORDER)
        if not foreign:
            return
        # Independently started offline verification can also overlap loading.
        # It must finish before play. Retry a process-exit race once for other PIDs.
        closing = any(row["phase"] == "closing" for row in roster.active)
        if retried and not closing and not all(map(_recorder, foreign)):
            raise RuntimeError("Unexpected game, launcher or recorder during pool startup")
        remaining(deadline)
        memory.check()
        game.check_alive()
        time.sleep(0.2)
        retried = True


def _play(job, game: ParallelGame, memory: MemoryGuard, deadline):
    memory.before_instance()
    game.start(memory, deadline)
    game.record(memory)
    children = pool_process.capture(game.info, game.recorder, evidence.RECORDER)
    _check_processes_before_play(job, children, game, memory, deadline)
    game.check_alive(background=True)
    memory.check()
    remaining(deadline)
    (game.folder / "play.flag").touch()
    if game.spec is None:
        while not game.playing():
            remaining(deadline)
            memory.check()
            game.check_alive()
            time.sleep(0.05)
    job.running(children)
    _emit("session_ready" if game.spec is None else "plan_ready", slot=game.name,
          pid=game.info.pid, hwnd=game.info.hwnd, run_dir=str(game.folder))
    while not game.done:
        remaining(deadline)
        memory.check()
        game.poll()
        if not game.done:
            time.sleep(0.1)


def _execute(job, args, out, spec, plan, capacity, waited):
    config, slot = job.config, job.slot
    # StagedGame's normal check rejects every live game. Admit only the verified siblings instead.
    staged = StagedGame(game_dir=slot.game, host_dll=args.dll, run_dir=out, check_processes=False, track_restore=True,
                        player_side=spec.get("playerSide") if spec else None)
    place = None if config.slots.index(slot) % 2 else upper_left
    game = ParallelGame(slot.name, staged, spec=spec, plan=plan, multi=slot.multi, place_xy=place)
    memory = MemoryGuard()
    deadline = time.monotonic() + args.timeout
    run._fresh_directory(out, slot.game)
    _emit("pool_acquired", slot=slot.name, run_dir=str(out), wait_seconds=waited, skipped=job.skipped)
    try:
        with display.keep_on(args.keep_display_on), ExitStack() as cleanup:
            cleanup.callback(game.close)
            cleanup.callback(job.closing)
            game.prepare()
            _play(job, game, memory, deadline)
    except BaseException as exc:
        staged.errors.append(f"{type(exc).__name__}: {exc}")
        raise
    finally:
        errors = []
        try:
            game.finish()
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
            errors.append(f"Cannot complete report: {exc}")
        details = dict(slot=slot.name, wait_seconds=waited, skipped=job.skipped, errors=staged.errors + errors,
                       capacity=capacity.as_dict(config.max_cpu_percent), memory=memory.summary(), **game.summary())
        details["passed"] = bool(not errors and game.done and game.report and game.report["passed"])
        evidence.write_json(out / "pool.json", details)
        _emit("pool_finished", **details)
    return 0 if details["passed"] else 1


def _submit(config, args):
    out = check_output(config, args.out)
    wanted = None
    if args.slot is not None:
        wanted = next((s.name for s in config.slots if s.name.lower() == args.slot.lower()), None)
        if not wanted:
            raise ValueError(f"Unknown pool slot: {args.slot}")
    spec = plan = None
    if args.plan is not None:
        spec = json.loads(args.plan.read_text(encoding="utf-8"))
        if not isinstance(spec, dict):
            raise ValueError("Plan must be a JSON object")
        plan = run.compile_plan(spec)
    started = time.monotonic()
    with pool_queue.request(config, out, wanted) as job:
        capacity = _admit(job, args, out, started)
        if capacity is None:
            return 3
        return _execute(job, args, out, spec, plan, capacity, round(time.monotonic() - started, 3))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="ra2-use pool", description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for action, help_text in (("check", "Check all idle copies without starting a game"),
                              ("status", "Show active slots, waiting callers and current capacity"),
                              ("run", "Queue one Plan or Session")):
        sub = actions.add_parser(action, help=help_text)
        sub.add_argument("--config", type=Path, default=os.environ.get("RA2_USE_POOL"),
                         help="Shared JSON pool configuration (default RA2_USE_POOL)")
        if action != "status":
            sub.add_argument("--dll", type=Path, default=DEFAULT_HOST_DLL)
        if action == "run":
            sub.add_argument("--slot", help="Wait for this specific named copy")
            sub.add_argument("--queue-timeout", type=int, default=600, help="Wait seconds, 0 tries once")
            sub.add_argument("--timeout", type=int, default=600, help="Run seconds after admission")
            sub.add_argument("--keep-display-on", action="store_true", help="Keep display on during this run")
            sub.add_argument("--out", type=Path, required=True, help="Fresh Evidence directory for this caller")
            modes = sub.add_mutually_exclusive_group(required=True)
            modes.add_argument("--plan", type=Path)
            modes.add_argument("--session", action="store_true")
    args = parser.parse_args(argv)
    if args.config is None:
        parser.error("--config or RA2_USE_POOL is required")
    if args.action == "run" and (args.queue_timeout < 0 or args.timeout < 1):
        parser.error("--queue-timeout must be nonnegative and --timeout must be positive")
    try:
        config = load_config(args.config)
        return _submit(config, args) if args.action == "run" else _status(config, args)
    except KeyboardInterrupt:
        print("Pool request interrupted", file=sys.stderr)
        return 130
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, csv.Error,
            sqlite3.Error, subprocess.SubprocessError) as exc:
        print(f"Pool: {exc}", file=sys.stderr)
        return 1
