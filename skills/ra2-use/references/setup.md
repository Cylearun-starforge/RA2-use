# Setup and self-test

The Skill provides instructions. The standalone `ra2-use` CLI works offline once you install the wheel. Offline review requires no source code or build tools. These examples assume Windows x64, PowerShell and Python 3.10+ with `venv` and `pip`.

## Files by task

Create a writable tools directory outside the game directory. Download the wheel and recorder from the [same release](https://github.com/Cylearun-starforge/RA2-use/releases/latest) into it. For offline tasks, download only what you need.

| Task | Required files and environment |
| --- | --- |
| View a Session summary, export a Plan or rebuild HTML | `ra2_use-<version>-py3-none-any.whl`, which includes the CLI and Skill |
| Verify a completed Plan offline | Also requires `recorder.exe` (x64) and a system H.264 decoder |
| Run live tests | All of the above, `RA2Use.dll` (x86), a system H.264 encoder and a game window that supports capture. The user supplies a single-player test copy containing `Syringe.exe`, the standard YR 1.001 `gamemd.exe`, `spawn.ini` and `spawnmap.ini`. |

Public releases do not include a prebuilt Control DLL. For live tests, check out the matching release tag and follow the [x86 build instructions](https://github.com/Cylearun-starforge/RA2-use#build-from-source) from the source root. Copy `out/host/RA2Use.dll` into the tools directory and record the tag and local SHA-256 hash. Leave the DLL there. The launcher temporarily deploys it to the game directory and removes it during cleanup. Use a fresh tools directory for each release to avoid mixing versions.

## Install once

- **Skill first**. [Install from the repository with the skills CLI](https://github.com/Cylearun-starforge/RA2-use#install-the-skill) or extract the optional `ra2-use-skill.zip` into your agent's skills directory, preserving the top-level `ra2-use/` folder. If you already used either method, install only the runtime and skip `install-skill`.
- **Wheel first**. Follow the commands below. CLI-only users can skip the Skill. Agents can use the copy bundled in the wheel.

In either case, open PowerShell in the tools directory and install the CLI. If you already have a working environment for this version, skip to [terminal configuration](#configure-each-terminal).

```powershell
$wheel = @(Get-ChildItem -LiteralPath . -File -Filter 'ra2_use-*-py3-none-any.whl')
if ($wheel.Count -ne 1) { throw 'Expected exactly one ra2-use wheel in the tools directory' }
python -m venv .venv
if ($LASTEXITCODE -ne 0) { throw 'Failed to create the virtual environment' }
& .\.venv\Scripts\python.exe -m pip install --no-index $wheel[0].FullName
if ($LASTEXITCODE -ne 0) { throw 'Failed to install the CLI' }
```

Run `.\.venv\Scripts\ra2-use.exe install-skill` only if you chose the bundled Skill. By default it syncs to the Codex and Antigravity skills directories. For another agent such as Gemini CLI, set `$skillsRoot` to its skills directory and append `--dest $skillsRoot`. This writes only to the specified destinations. Repeat `--dest` for additional locations. Check each reported directory for `SKILL.md`, `agents/openai.yaml` and all three documents under `references/`.

## Check for updates and verify versions

Identify how the Skill was installed. Wait for any active QA run to finish and restore its files before changing versions. If the user only requests a check, report the installed version, latest stable release and any mismatches. Leave files unchanged.

- **skills CLI**. Run `npx skills check ra2-use -p` in the original project. Use `-g` for a global installation. Read the output because exit code 1 can also indicate local changes, missing files or a failed query. If the user requests updates from the default branch, run `npx skills update ra2-use -p` or its `-g` equivalent. This updates only the Skill. Installation and updates respect the user's [telemetry settings](https://github.com/vercel-labs/skills#telemetry).
- **Pinned version**. Set `$tag` to the desired release tag and run `npx skills add "https://github.com/Cylearun-starforge/RA2-use/tree/$tag/skills/ra2-use" --skill ra2-use --agent codex --copy`. Keep the original installation scope. Alternatively, use `ra2-use-skill.zip` from that tag.
- **Wheel or ZIP**. Reinstall the runtime in a fresh tools directory using files from one release. Replace the existing Skill using the new wheel's `install-skill` command or the matching ZIP. Avoid duplicate installations under the same Skill name.

After [configuring the terminal](#configure-each-terminal), run this read-only check in the tools directory. It requires GitHub CLI with access to the repository. It checks the recorder against the installed CLI's tag and shows the latest stable version for comparison. It queries only version and release asset metadata visible to your account. No local files are uploaded.

```powershell
$repo = 'Cylearun-starforge/RA2-use'
$version = & .\.venv\Scripts\python.exe -I -c "from importlib.metadata import version; print(version('ra2-use'))"
if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+$') { throw 'Cannot determine the CLI release version' }
$tag = "v$version"
$latest = gh release view -R $repo --json tagName --jq .tagName
if ($LASTEXITCODE -ne 0) { throw 'Cannot query the latest release. Check connectivity and repository access.' }
"Installed CLI $tag / latest stable release $latest"
$release = gh api "repos/$repo/releases/tags/$tag" | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $release.tag_name -cne $tag) { throw 'Cannot verify the release tag' }
if ($env:RA2_USE_RECORDER) {
    $asset = @($release.assets | Where-Object { $_.name -ceq 'recorder.exe' })
    if ($asset.Count -ne 1 -or $asset[0].digest -notmatch '^sha256:[0-9a-f]{64}$') { throw 'Missing recorder.exe release digest' }
    $hash = (Get-FileHash -LiteralPath $env:RA2_USE_RECORDER -Algorithm SHA256 -ErrorAction Stop).Hash
    if ("sha256:$hash" -ine $asset[0].digest) { throw "recorder.exe does not match $tag" }
    "recorder.exe matches $tag"
} else {
    'RA2_USE_RECORDER is unset. Recorder verification skipped.'
}
```

The public release check covers only the recorder. For a locally built DLL, run `Get-FileHash -LiteralPath $env:RA2_USE_HOST_DLL -Algorithm SHA256` and compare against the tag and hash recorded at build time. A match only confirms that the file matches your record. The filename, timestamp and ABI alone cannot establish the version. For older releases that included DLLs, compare `Get-FileHash -LiteralPath .\RA2Use.dll -Algorithm SHA256` with the digest of the same asset in each candidate release. Use the Skill from a matching tag. Several tags may share the same DLL. For a local build, an unmatched file or an offline check without a trusted digest, report “release version unconfirmed.” Never assume the latest version.

## Configure each terminal

Open PowerShell in the same tools directory. Repeat this setup in the second terminal for a Session. These settings affect only the current process and its children. For offline work, omit paths to binaries you won't use.

```powershell
$tools = (Get-Location).Path
$env:Path = "$tools\.venv\Scripts;$env:Path"
$env:RA2_USE_HOST_DLL = Join-Path $tools 'RA2Use.dll'
$env:RA2_USE_RECORDER = Join-Path $tools 'recorder.exe'
Get-Command ra2-use
ra2-use --help
```

Check that the command resolves to this directory's `.venv\Scripts` and that the help lists the required subcommand. You can also use `python -m ra2_use` in the same environment.

Before recording for the first time, run the self-test while no other QA run is active. It generates synthetic video in a separate directory without starting the game. It requires system H.264 encoding and decoding support.

```powershell
$test = Join-Path $tools ("self-test-" + [guid]::NewGuid())
& $env:RA2_USE_RECORDER --self-test $test
```

Expect exit code 0 and confirmation that the recorder decoded 24 H.264 frames, distinguishing 12 new frames from 12 duplicates. The test also creates `black.mp4` to check detection of a black screen with only a bright border.

## Recording conditions

`doctor`, `pair --check` and `pool status` read the current session's `display` state without changing it. When the display is `off`, some renderers may capture only the border. If the state is `unknown` or `dimmed`, inspect screenshots from a short Plan first. Keep the window within the desktop. Other windows may cover it. Do not minimize it.

By default, the tools leave display power unchanged. Only with explicit user permission to wake the display or keep it on, add `--keep-display-on` to `run`, `pair` or `pool run`. This option may wake the display. Cleanup releases the request without changing the system power plan. It cannot unlock the screen or guarantee correct rendering. Inspect the images before starting a long test.

## Set input and output paths

Use the paths the user supplies. For offline review, set only `$run` to an existing Evidence directory. For a new run, set `$game` to the single-player copy, optionally using an existing `$env:RA2_USE_GAME`. For a fixed Plan, also set `$scenario` to the UTF-8 JSON file.

The example reads the game directory from the environment. Create a fresh output path in the user's workspace outside the game directory. Skip the first line if `$game` is already set. In the second Session terminal, use the `run_dir` returned in the first terminal instead of generating another `$run`.

```powershell
$game = (Resolve-Path -LiteralPath $env:RA2_USE_GAME -ErrorAction Stop).Path
$run = Join-Path (Get-Location).Path ("run-" + [guid]::NewGuid())
```

Return to the [single-player QA workflow](../SKILL.md) to choose live testing or offline review.

## Paired runs

Use the experimental `pair` command only when the user explicitly allows two simultaneous runs and your task currently has permission to launch. One Windows computer is enough. A single launcher manages both runs. Other tasks must wait until it finishes restoring both copies. Use `run` if you have only one copy or insufficient memory.

### Prepare two single-player copies

1. The user supplies two complete copies. Set `$first` and `$second` to their respective directories. Check them with `ra2-use doctor --game $first` and `ra2-use doctor --game $second`. Keep both copies and the output directory separate, with no nesting. Avoid hard links, symbolic links and junctions in either copy. Configure both for windowed single-player skirmishes with observer mode off.
2. Keep the first copy's original launch configuration. The second must support the standard CnCNet Spawner [0.0.0.17](https://github.com/CnCNet/yrpp-spawner/releases/tag/v0.0.0.17) or [0.0.0.18](https://github.com/CnCNet/yrpp-spawner/releases/tag/v0.0.0.18). Try `CnCNet-Spawner-v0.0.0.17.zip` first. The second game's root directory must contain the package's `CnCNet-Spawner.dll` and must exclude `cncnet5.dll`. Do not mix distribution variants. RA2-use does not bundle, download or replace these files.
3. Confirm **which settings file the second copy actually reads**. Set the two options below in its existing `[Debug]` section, creating the section only if missing. Set `$ini` to the filename, normally `RA2MD.ini`. Use the actual name for a custom file. The `--second-ini` option only tells preflight which file to check. It does not change which file the game reads.

```ini
[Debug]
SkipCreateAppMutex=true
ForceMultiplayer=false
```

### Read-only preflight

Run this in a workspace outside both game directories. Substitute the filename confirmed above.

```powershell
$ini = 'RA2MD.ini'
$out = Join-Path $PWD ("pair-" + [guid]::NewGuid())
$pairArgs = @('--game', $first, '--second-game', $second, '--second-ini', $ini, '--out', $out)
ra2-use pair @pairArgs --check
if ($LASTEXITCODE -ne 0) { throw 'Paired run preflight failed' }
```

`pair_compatible` means the file, process and memory checks passed. This check neither starts the game nor creates the output directory. Also check `display` against the [recording conditions](#recording-conditions). Before the first launch, you need at least 3200 MiB of available physical memory and 5500 MiB of remaining commit capacity. The launcher checks again at runtime. Each game process has a working set limit of 896 MiB. Leave additional memory for the launcher, both recordings and other applications.

### Choose a run mode

- **Two Plans**. Set `$planA` and `$planB` to the two JSON files and run `ra2-use pair @pairArgs --plans $planA $planB --timeout 600`. Wait for the command to exit, then run `ra2-use verify` separately on `first` and `second` under `$out`.
- **Two Sessions**. Run `ra2-use pair @pairArgs --session --timeout 600` in the first terminal. After `pair_ready`, set `$a` and `$b` in the configured second terminal to the reported `first.run_dir` and `second.run_dir`, respectively. Use one caller per run. Query object IDs, state and coordinates independently for each Session.

```powershell
ra2-use session --run $a state
ra2-use session --run $b state
# Act on each Session independently. Ending one leaves the other running.
ra2-use session --run $b end
ra2-use session --run $a end
```

The games load sequentially and share a timeout that includes startup. The first game may already be hundreds of frames ahead. Do not synchronize them by absolute frame number. Keep both windows on the desktop and neither minimized. To pin the second game to a logical processor, append a single-bit mask such as `--second-affinity 4` to the launch command. The mask `4` selects the third logical processor. By default, affinity stays unchanged.

After the coordinator exits, inspect `$out/pair.json` and follow [offline review](../SKILL.md#offline-review) for each subdirectory. Report success only if the pair and both individual runs passed and both copies were restored. For failures, see [paired run troubleshooting](troubleshooting.md#one-or-both-paired-runs-fail-to-start-or-pass).

## Pool configuration

The experimental `pool` command lets multiple agents under one Windows account request single-player copies independently. Agree on participants and a concurrency limit with whoever holds launch permission. All participants must use the same local configuration. Wait for every task to exit before changing it. This pool cannot run alongside `run`, `pair` or another pool.

The user creates a local `pool-config.json` outside all game and output directories, encoded as UTF-8 without a BOM. This example has three slots and allows up to two concurrent runs.

```json
{
  "version": 1,
  "max_parallel": 2,
  "max_cpu_percent": 80,
  "slots": [
    {"name": "main", "game": "copies/main"},
    {"name": "east", "game": "copies/east", "ini": "RA2MD.ini"},
    {"name": "west", "game": "copies/west", "ini": "RA2MD.ini"}
  ]
}
```

- Each `game` points to a complete, independent local copy. Use an absolute local path or a path relative to the configuration file. Follow the [copy requirements](#prepare-two-single-player-copies). Keep the first copy's original launch configuration. Every other copy must meet the second copy's Spawner and `[Debug]` requirements. Set `ini` to the filename the game reads, defaulting to `RA2MD.ini`.
- Each `name` must be unique within the pool, ignoring case. Use 1–32 ASCII letters, digits, underscores or hyphens, starting with a letter or digit. Avoid reserved Windows names. For automatic allocation, all copies should offer equivalent test conditions. If a task requires a particular copy, add an option such as `--slot east` to `pool run`.
- Set `max_parallel` to an integer from 1 to the number of slots, within the approved concurrency limit. It defaults to the smaller of 2 and the slot count. Set `max_cpu_percent` to an integer from 1 to 100 (default 80). New jobs [stay in the queue](troubleshooting.md#pool-queues-and-interruptions) when resources are insufficient.

### Check the pool and submit a run

In each terminal, point `$pool` to the same configuration file. Alternatively, set `$env:RA2_USE_POOL` to its absolute path and omit `--config $pool` below.

1. **Check**. While the pool is idle, run `ra2-use pool check --config $pool` for a read-only check of all slots. Confirm exit code 0 and `status=pool_compatible`. While jobs are running, use `ra2-use pool status --config $pool` to inspect [queue and recording conditions](troubleshooting.md#pool-queues-and-interruptions).
2. **Submit**. Each agent chooses a fresh, unique `$run` outside all game copies and runs `ra2-use pool run --config $pool --out $run --session`. For a fixed Plan, replace `--session` with `--plan $scenario`. Submit one run per process and keep it running through cleanup.
3. **Operate**. Read JSON from standard output one line at a time. `pool_waiting` means the job is queued. `pool_acquired` means it has a slot. After `session_ready`, start at step 2 of [Interactive Session](../SKILL.md#interactive-session), pointing `session --run` to your own `$run`. A Plan runs automatically and emits `plan_ready` when ready.
4. **Review**. Normal cleanup emits `pool_finished`. After the process exits, inspect the `pool.json` summary in the run directory and follow [offline review](../SKILL.md#offline-review).
