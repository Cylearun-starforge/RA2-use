# Troubleshooting

## Exit codes by command

| Command | 0 | Other codes |
| --- | --- | --- |
| `doctor` | Preflight passed | 1 check `errors`, 2 check arguments |
| `run` | `passed=true` | 1 preflight, execution or evaluation failed, 2 invalid arguments or a passing Session scenario with an unrecognized exit, 130 user interrupt |
| `pair` | Preflight passed with `--check`, or both runs passed and both copies were restored | 1 preflight, execution or either run failed, 2 invalid arguments, 130 user interrupt |
| `pool check`, `pool status` | Preflight passed for `pool check`. For `pool status`, the command successfully read the state | 1 check `blockers` or the error message, 2 check arguments |
| `pool run` | Run passed and copy restored | 1 preflight, execution or evaluation failed, 2 invalid arguments, 3 queue timeout, 130 user interrupt |
| `session` | Request completed | 1 failure, refusal or I/O error, 2 invalid command syntax, 3 timeout, 4 game exited |
| `verify` | Evidence for the completed Plan is consistent | 1 scenario checks, snapshots, video or capture liveness failed, 2 missing or malformed data, mismatch in any of the five columns or decoder unavailable |
| `report` | Rewrote `index.html` in the run directory | 2 check `report.json`, events and write permissions |
| `install-skill` | Skill synchronized | 2 check the destination path, write permissions and package contents |

## Offline Verification failures

- **Exit 1**. Review failed entries in `checks` against `events.log`, `step-*.png`, `result.txt` and the `decoded_frames` count in `report.json`. If `capture.json` exists, also check `capture.live`.
- **Exit 2**. Use only trusted Evidence from a completed Plan. Look for `scenario.json`, `plan.txt`, `events.log`, `report.json`, `result.txt` and `game.mp4`. Compare all five columns row by row (frame, verb, argument, X and Y), including key codes and unused numeric values. Keep the originals. If the decoder is unavailable, check the recorder using the [setup guide](setup.md).
- **Only logs remain**. A crash can prevent the launcher from writing `report.json`. If you have logs from this run, use `ra2-use report $run` to rebuild `index.html` for diagnosis. Inferences on the page do not change the original verdict. Keep Evidence, logs, backups and memory dumps local.

## Preflight and game directory

- **Missing files**. Check `RA2_USE_HOST_DLL` and `RA2_USE_RECORDER` in the current shell against the [setup guide](setup.md). You can also specify the Control DLL with `--dll` for `doctor`, `run`, `pool check` and `pool run`. For a single run, `RA2_USE_GAME` can replace `--game`.
- **Directory or processes in use**. `run` fails immediately if another run is active or it cannot verify processes. Identify who owns each `Syringe.exe`, `gamemd.exe` and `recorder.exe` process and any existing `RA2Use.dll` in the game directory. Wait for the original run to finish and confirm restoration. Do not overwrite files, force processes to stop or start another run concurrently.
- **Incompatible engine**. `doctor --game $game` requires `Syringe.exe` and a standard YR 1.001 `gamemd.exe` in the same directory (size `0x497110`, PE timestamp `0x3BDF544E`, CRC32 `0x54CC0A13` or `0x89B510CE`). Neither `gamemd-spawn.exe` nor the original RA2 is supported.
- **Game settings**. In `spawn.ini`, `[Settings]` requires `PlayerCount=1`, `AIPlayers=0..7` and `Scenario=spawnmap.ini`. The map must exist. Network settings and observers are prohibited. If an existing `ddraw.ini` specifies fullscreen mode or invalid dimensions, the launcher temporarily selects a bordered `1280×720` window. If the file is missing, check whether the active renderer supports window capture.
- **Restoration**. Let the launcher finish cleanup. Check `restored`, `errors`, `original_spawn_sha256` and, if present, `original_ddraw_sha256` in `report.json`. If restoration looks wrong, suspend further runs, preserve Evidence and backups, and verify the original file hashes. Do not delete the log directory or overwrite files with matching names.

## One or both paired runs fail to start or pass

- If `--check` fails, review the [paired run setup](setup.md). The two copies must be independent. If memory is low, wait for available physical memory and commit headroom to recover or use a single run. Do not force other applications to close.
- If the second run never becomes ready, inspect `second/Syringe.log` and `second/debug.log`. Confirm which INI file the game actually read. Look for the generic Spawner initialization entry and `[Spawner] Skip create AppMutex.`. Preflight checks only the configuration on disk and can pass even if you edited the wrong file.
- If an error occurs after startup, check `pair.json` first, then the reports in `first` and `second`. One game may still be running after the other exits. Check video and restoration for both runs and keep the original failure records. Treat `0xC0000374` during shutdown as a failure.

## Pool queues and interruptions

Run `ra2-use pool status --config $pool` for a read-only view of the same [pool configuration](setup.md). Compare it with `position` and `blockers` in this run's `pool_waiting` event. The command only repeats the event when the position or reason changes.

- **Preflight fails**. If you see `pool_in_use`, wait for active jobs to finish before checking the whole pool. For `invalid_slot`, read the affected slot's `error`.
- **A slot is free but the job is waiting**. Check `active_count`, `queued_count` and `slots[].state`. Wait if the pool has reached its concurrency limit, a job is loading or cleaning up, the requested slot is busy or another launcher holds exclusive access.
- **Insufficient resources**. Check `capacity`. The pool pauses new assignments if CPU usage exceeds the configured limit or cannot be measured, available physical memory falls below 2000 MiB or commit headroom falls below 3300 MiB. Also check `display` against the [recording requirements](setup.md).
- **Timeout or cancellation**. `--queue-timeout` defaults to 600 seconds. Set it to 0 for one attempt. A queue timeout emits `pool_timeout` and exits with code 3 before staging game files. Once the pool assigns a slot, a separate `--timeout` starts, also 600 seconds by default. If you interrupt your own process with Ctrl+C, wait for cleanup and exit code 130.
- **Unexpected process exit**. Confirm restoration even if the queue entry has disappeared. `external_process` means the pool found a game, launcher or recorder process of unknown ownership. Identify the owner first. Do not force other jobs to stop, clear the queue or overwrite leftover files.
- **Unrestored copy**. `state=needs_restore` indicates a `.RA2Use.pending` marker, a leftover `RA2Use.dll` or temporary launcher backups. `no_clean_slot` means no clean copy is available. Automatic assignment skips slots awaiting restoration and lists them in `skipped` in the `pool_acquired` event. Requests for a specific unrestored slot fail.
- **Manual recovery**. `.RA2Use.pending` contains the run's Evidence path. Confirm that the owning job and its child processes have exited. Preserve the current state, restore files using `stage.json`, the original manifest and backups, then verify hashes. Only after confirming restoration should you move the marker into the run's Evidence directory and repeat `pool check`. If you cannot verify restoration, preserve the copy and use a verified clean copy.

## Sessions and recording

- **Timeout**. When the client disconnects, the executor withdraws pending Actions. An Action may have executed even if the client received no reply. Check `index`, `frame`, `status` and `reason` in `session.jsonl`, then look for `qa session refused` or `qa session withdrawn` in `events.log`. Normally use `end`. The `leave` command directly requests game exit and can leave an incomplete record.
- **Targeting**. For `not-visible` or `shrouded=true`, select a target visible to the player. `camera` only moves the view and cannot reveal shrouded areas. `grid --type` requires the sidebar type to be `ready`. If projection fails, check the camera, type, offsets and viewport. Convert screenshot coordinates to game client coordinates.
- **Missing readiness signals**. Check `Syringe.log` for a missing `game.ready` and `recorder.log` for a missing `recording.ready`. Inspect `window.ever_foreground`, `capture.json`, `game.mp4` and `step-*.png`. Capture fails if the longest frame gap exceeds 1000 ms or a screenshot uses a frame older than 500 ms.
- **Black screen**. Fresh frames may show only the window border. If `black_video=true`, `capture.nonblack=0` or `capture.black_screenshots` is nonempty, check the [display and recording requirements](setup.md), inspect the renderer and review the affected screenshots. Never use all-black screenshots for UI acceptance. Confirm the environment and retest in a new directory.
- **Sample count mismatch**. `capture.sample_mismatch=true` means the sample count differs from the decoded frame count. Confirm that the recorder and CLI come from the same release and both finished normally. Older runs may lack image statistics or even `capture.json`. Report only conclusions supported by the available records.

## Crashes during startup or gameplay

1. Read `report.json`. If `expected_teardown=true` (older records use `known_exit_issue=true`) and there was no `fault` or forced termination, omit the teardown notice and continue checking the run result, video and restoration. For other anomalies, review `engine_exit`, `launcher_exit`, `loop_finished` and `result.txt`. A missing `game.ready` still means startup failed. Exit codes alone cannot establish the cause.
2. Read the top of `index.html` and the [Fault report fields](actions-and-state.md). Cross-check `location`, the logical frame and the latest Action against this run's `Syringe.log`, `except.txt`, `debug.log` and `events.log`. Resolve module offsets with local symbols from the same build. Never reuse load addresses across runs.
3. If diagnostics are incomplete, keep the original logs and record the last confirmed event and any remaining uncertainties. Treat any in-game fault as a failure even if other checks pass.

For crashes before `game.ready`, both the frame number and Action may be `null`. For a new `Debug/snapshot-YYYYMMDD-hhmmss/extcrashdump.dmp` from this run, the tool extracts only module filenames, base addresses, sizes and available access violation details. It writes `modules.json` in the corresponding snapshot directory under Evidence. The original dump stays in the game directory, and `fault.dump` is relative to that directory. For a matching exception, `fault.access` identifies the operation and target address. If older Evidence includes the original snapshot, `report` can fill in location details on the page. In that case the dump path is relative to Evidence.
