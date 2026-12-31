# RA2-use

**English** · [简体中文](README.zh-CN.md)

Test single-player skirmishes in *Command & Conquer: Red Alert 2 – Yuri’s Revenge* on Windows. Use a **Session** to issue commands, inspect game state and capture screenshots. Export those actions as a **Plan** and replay them by game frame. You can also verify recordings and investigate failures offline.

Live tests require standard YR 1.001, Syringe and a game copy you have permission to test. Only single-player, non-observer skirmishes are supported. By default, `run` reserves the machine for one game. With explicit permission for concurrent tests, use `pair` for two games on one desktop or `pool` to queue agents across isolated copies. Both modes are experimental.

## Fair play

Use RA2-use only for authorized single-player testing and offline review. Do not use it to automate multiplayer matches, play on someone else’s behalf, reveal hidden information or evade anti-cheat measures. We will not support these uses or accept contributions that enable them or weaken single-player checks.

This statement describes project conduct and support policy. It adds no license restrictions.

## Single-player demo

In an offline skirmish on *Heck Freezes Over*, a player described an Allied opening in plain language. An AI agent wrote a controller with map-specific targets for construction, mining and initial scouting. The controller then adjusted scout routes as the fog lifted and sent engineers to capture all eight oil derricks it discovered. The game loop made no calls to a language model.

[Download the demo · MP4 · 87 s · 6.1 MB](https://github.com/Cylearun-starforge/RA2-use/releases/download/v0.5.0/RA2-use-brief-en.mp4) · [Controller and setup](examples/ice/README.md)

This project is not endorsed by or affiliated with EA or its licensors.

## Author’s position

I oppose Anthropic’s restrictions on access for users in China. I also object to its decision to limit research on language model pretraining in public releases while exempting its own research models. I see this as a double standard, particularly from a company that has benefited from the work of so many authors.

I ask contributors to avoid using Claude, Claude Code or other Anthropic products to generate contributions to RA2-use. This is a personal request and adds no license conditions. Read the [full statement](AUTHOR-STATEMENT.md#authors-statement-on-anthropic).

<a name="安装-skill"></a>

## Install the Skill

The [skills CLI](https://github.com/vercel-labs/skills/blob/main/docs/commands.md#skills-add) requires Git and Node.js 22.20 or later. The command below installs the Skill in the current project. Add `--global` for use across projects or to keep the Skill and its `skills-lock.json` source record out of a shared workspace.

```powershell
npx skills add https://github.com/Cylearun-starforge/RA2-use --skill ra2-use --agent codex --copy
```

This command respects the default telemetry settings of the Vercel skills CLI. Installations with telemetry enabled can count toward [automatic listing on skills.sh](https://skills.sh/docs/faq). To opt out, set `$env:DISABLE_TELEMETRY = '1'` before running the command. This also disables security audit requests from the CLI. CI installation tests disable telemetry.

Check that your agent can find `ra2-use`. For Git access errors, test connectivity and permissions with `git ls-remote https://github.com/Cylearun-starforge/RA2-use HEAD`. The default branch may be ahead of the released runtime. See [updates and DLL version checks](skills/ra2-use/references/setup.md).

Choose just one installation method. Two alternatives are available.

- **Pin a release.** Download `ra2-use-skill.zip` from [GitHub Releases](https://github.com/Cylearun-starforge/RA2-use/releases) and extract it into the agent’s skills directory. A single `ra2-use/` folder should contain `SKILL.md`, `agents/` and `references/` directly.
- **Use the installed CLI.** Run `ra2-use install-skill` to copy the Skill bundled with the wheel to Codex and Antigravity. Use `--dest` to specify a different parent directory.

## Run tests

**Live runs require a local x86 build of `RA2Use.dll` from the matching release tag.** See [Build from source](#build-from-source) and [third-party notices](THIRD-PARTY-NOTICES.md). Offline review works without the DLL.

The Skill provides instructions. To execute commands, follow [setup and preflight](skills/ra2-use/references/setup.md) to prepare Python 3.10+ and matching release files. CLI users can skip the Skill.

| Task | Start here |
| --- | --- |
| Check launch, state and screenshots | [Session and Plan guide](skills/ra2-use/SKILL.md) |
| Control units or the UI, then export and replay | [Interactive Session](skills/ra2-use/SKILL.md) · [Actions and state](skills/ra2-use/references/actions-and-state.md) |
| Run two Plans or Sessions together | [Paired runs](skills/ra2-use/references/setup.md) · [Test workflow](skills/ra2-use/SKILL.md) |
| Queue Plans or Sessions from multiple agents | [Pool configuration](skills/ra2-use/references/setup.md) |
| Verify a completed test or rebuild its report | [Offline review](skills/ra2-use/SKILL.md) |
| Diagnose launch, recording, exit or restoration failures | [Troubleshooting](skills/ra2-use/references/troubleshooting.md) |

<a name="本地安装与构建"></a>

## Build from source

On Windows x64, install the Visual Studio 2022 C++ tools for x86 and x64, Windows SDK, system H.264 codecs, Git, CMake 3.25+, Ninja and Python 3.10+. Open PowerShell at the repository root. The first x86 build fetches [pinned YRpp headers](cmake/YRpp.cmake).

```powershell
python -m venv .venv
$env:Path = "$(Get-Location)\.venv\Scripts;$env:Path"
python -m pip install -e ".[dev]"
cmake --preset x86
cmake --build --preset x86
ctest --preset x86
cmake --preset x64
cmake --build --preset x64
ctest --preset x64
python -m pytest -q -ra
ruff check .
```

Check that CTest passes on both architectures and that pytest and Ruff pass. These checks require no game installation. Before a live run, complete the separate [preflight checks](skills/ra2-use/SKILL.md).

## Maintenance and releases

- Before changing controls, check the [glossary](GLOSSARY.md), [architecture decisions](docs/adr/) and [contributor guide](AGENTS.md).
- Keep synthetic tests separate from live validation. Keep real recordings, logs, dumps and backups in the test workspace.
- [GitHub Actions](.github/workflows/windows.yml) produces short-lived artifacts on pushes to `main` and manual runs. Review the release contents before pushing a `vX.Y.Z` tag matching the wheel version. The workflow publishes the wheel, recorder and Skill archive after tests pass.

## License

[GPL-3.0-or-later](LICENSE) with [attribution and origin terms](NOTICE). See [third-party notices](THIRD-PARTY-NOTICES.md) and [trademark policy](TRADEMARK.md).
