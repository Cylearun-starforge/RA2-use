---
name: ra2-use
description: "Set up ra2-use for single-player skirmishes in Red Alert 2: Yuri's Revenge on Windows. Use a Session to test unit orders, custom UI, and hotkeys. Export or replay regression Plans, launch two runs together, share a pool across agents, verify Evidence offline, review recordings, or investigate crashes."
---

# RA2-use single-player QA

**Authorized single-player QA and offline review only.** Never join online matches, play on a player's behalf, access information hidden from the player, or bypass anti-cheat protections. Keep the QA activation, single-player, and non-observer checks in place. If you cannot confirm eligibility, limit work to offline review. Do not launch the game or issue Actions.

If you already have trusted Evidence, set `$run` to its directory and go straight to [offline review](#offline-review). Installing the Skill alone does not make the CLI available. Follow [setup and self-checks](references/setup.md) before first use, after switching terminals, or if the shell cannot find `ra2-use`.

When the user asks about updates, after switching versions, or if commands differ from the instructions, [check the Skill source and CLI and DLL versions](references/setup.md#check-for-updates-and-verify-versions). Do not install updates when asked only to check. Reviewing existing Evidence requires no network access.

## Choose a launch mode

Confirm which task has permission to launch. During a handoff, wait for the previous task to finish restoring the game before launching. Concurrent runs require explicit user authorization. Stay within the approved limit. Never force other processes to stop.

- **One exclusive run** is the default. Use `run` as described below.
- **Two runs together** require [two separate game copies](references/setup.md) and a single `pair` command.
- **Independent jobs from multiple agents** use the same [pool configuration](references/setup.md). Each agent submits its own `pool run`. See [troubleshooting](references/troubleshooting.md) for queue or shutdown problems.

## Start a run

Use only authorized single-player skirmishes with Syringe and YR 1.001. Never run as an observer. Run `ra2-use doctor --game $game` and confirm exit code 0, an empty `errors` list, and the expected values for `extensions` and `ddraw.will_stage`. If `display=off`, check the [recording requirements](references/setup.md) first. Do not turn on the display without permission.

For each `--out`, choose a new, empty, writable directory outside the game directory. Keep the game window within the desktop and unminimized. Other windows may cover it. Control the game only through the CLI.

### Fixed Plan

Set `$scenario` to the JSON file. See [Plan format and Action parameters](references/actions-and-state.md) when writing or editing it. Run `ra2-use run --game $game --plan $scenario --out $run`, wait for the process to exit, then [review the Evidence offline](#offline-review).

### Interactive Session

1. In the first terminal, run `ra2-use run --game $game --session --out $run --timeout 600`. Wait for `session_ready`. In a second terminal, set `$run` to the absolute path returned in `run_dir`.
2. In the second terminal, run `ra2-use session --run $run state`. Confirm `singlePlayer=true`, `session=playing`, and `inputAllowed=true`. Use [state and Action parameters](references/actions-and-state.md) to select IDs and target cells from this run. For UI tests, first run `ra2-use session --run $run screenshot before` and convert screenshot positions to client-area coordinates.
3. Use one caller only. Record `status`, `frame`, and `reason` for each request. Check subsequent state or screenshots to confirm the effect. After a failure or timeout, inspect the records first. Never retry automatically.
4. Run `ra2-use session --run $run end`. Wait for the first terminal's process to exit, then review the original Session. For regression testing, [export and replay](references/actions-and-state.md#export-and-replay) in a separate run.

## Offline review

- **Session** — Run `ra2-use session --run $run summary` and check for `result=complete`. Trace every `failed`, `refused`, and `withdrawn` count back to `session.jsonl` and `events.log`. Report failed Actions even if the run passed.
- **Completed, trusted Plan** — Run `ra2-use verify $run`. For a replay, use the actual replay directory. Exit code 0 and `recheck_passed=true` confirm that the records agree. Verification does not apply to the original Session or an exported Plan that has yet to run.
- **HTML report** — Run `ra2-use report $run` only to rebuild the report. It overwrites `index.html` in that directory. You can read existing `index.html` and `report.json` files without the CLI.

Report the Evidence path, key logic frames, observed effects, and corresponding screenshots or footage. Each run must have both `passed=true` and `restored=true` to pass. Plans must also pass Verification. Spot-check each recording against the Actions from its own run. You can omit routine shutdowns the tool confirms as expected.

For crashes, failed Verification, black frames, interrupted recordings, or failed restoration, use [troubleshooting](references/troubleshooting.md) to identify and report the stage that failed. An in-game crash always fails the run.
