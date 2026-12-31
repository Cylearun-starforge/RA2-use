# RA2-use

[English](README.md) · **简体中文**

在 Windows 上测试《红警 2：尤里的复仇》单机遭遇战。用 Session 逐步操作、查看状态和截图，将操作导出成 Plan 再按逻辑帧回放。已有测试记录时，可直接离线核验录像或定位故障。

实机要求标准 YR 1.001、Syringe 和获准使用的单机副本。只支持单人、非观察者遭遇战。默认 `run` 全机独占一局。获准并发后，同一桌面上可用 `pair` 一次启动两局，或用 `pool` 让多个 Agent 分别排队申请独立副本。两种方式均为实验性功能。

## 禁止滥用

RA2-use 仅支持经授权的单机测试和离线复查。请勿用于联机对战、代打、获取玩家不可见的信息或规避反作弊。项目不接受削弱单机检查或为联机对战提供自动操作的贡献，也不提供相关支持。

本声明说明项目的行为准则和维护范围，不增加许可证限制。

## 单机演示

玩家用自然语言描述盟军开局，AI 据此编写控制脚本。在冰天雪地（Heck Freezes Over）地图上，脚本使用预设的建筑、矿区和初始探路目标，随后根据视野调整路线，派工程师占领了侦察发现的 8 座油井。游戏过程中没有逐帧调用大模型。

[下载英文演示 · MP4 · 87 秒 · 6.1 MB](https://github.com/Cylearun-starforge/RA2-use/releases/download/v0.5.0/RA2-use-brief-en.mp4) · [演示脚本与运行条件](examples/ice/README.md)

本项目独立开发，与 EA 及其许可方无隶属关系，未获其背书。

## 作者立场

我反对 Anthropic 对中国用户的服务限制，也反对它在公开模型上限制大语言模型预训练研究，却为自己的内部研究模型保留这项能力。在我看来，一家受益于无数人知识成果的公司，对内外研究者采取这样的双重标准，值得公开反对。

我选择在 RA2-use 中表明立场，请贡献者避免使用 Claude、Claude Code 或其他 Anthropic 产品为本项目生成贡献。

这是我的个人请求，不附加任何许可条件。详见[作者声明](AUTHOR-STATEMENT.md)。

## 安装 Skill

使用 [skills CLI](https://github.com/vercel-labs/skills/blob/main/docs/commands.md#skills-add) 需 Git 和 Node.js 22.20 或更高版本。以下命令安装到当前项目。共享工作区或跨项目使用时加 `--global`，避免把 Skill 副本和记录仓库来源的 `skills-lock.json` 写进其他项目。

```powershell
npx skills add https://github.com/Cylearun-starforge/RA2-use --skill ra2-use --agent codex --copy
```

此命令沿用 Vercel skills CLI 的默认遥测设置。允许遥测的安装可计入 [skills.sh 的自动收录统计](https://skills.sh/docs/faq)。若要退出，在运行命令前设置 `$env:DISABLE_TELEMETRY = '1'`。该设置也会关闭 CLI 的安全审计请求。CI 安装测试保持关闭遥测。

检查更新或确认本地 DLL 与 CLI 是否同版，见[版本核对](skills/ra2-use/references/setup.md)。从默认分支安装的 Skill 可能领先于已发布的运行时。

安装完成后，确认 Agent 可找到 `ra2-use`。如遇 Git 访问错误，先用 `git ls-remote https://github.com/Cylearun-starforge/RA2-use HEAD` 检查读取权限和连接。

也可选以下一种方式，避免重复安装。

- **固定到某次发布**。从 [GitHub Releases](https://github.com/Cylearun-starforge/RA2-use/releases/latest) 下载 `ra2-use-skill.zip`，解压到 Agent 的技能父目录。确认只有一层 `ra2-use/`，其下能直接找到 `SKILL.md`、`agents/` 和 `references/`。
- **已安装 CLI**。运行 `ra2-use install-skill`，将 wheel 内置的同版 Skill 同步给 Codex 和 Antigravity。指定其他技能父目录时用 `--dest`。

## 运行测试

**实机需从对应版本标签[自行构建](#本地安装与构建) x86 控制 DLL**，参见[第三方说明](THIRD-PARTY-NOTICES.md)。离线复查无需 DLL。

Skill 提供操作指引。要实际执行命令，按[安装与自检](skills/ra2-use/references/setup.md)准备 Python 3.10+ 和所需的同版构建产物。只用 CLI 时可以跳过 Skill 安装。

| 任务 | 从这里开始 |
| --- | --- |
| 第一次运行，检查启动、状态和截图 | [Session 与 Plan 指南](skills/ra2-use/SKILL.md) |
| 逐条操作单位或界面，导出后回放 | [交互探索](skills/ra2-use/SKILL.md)、[动作与状态](skills/ra2-use/references/actions-and-state.md) |
| 一次运行两份 Plan 或两个 Session | [同桌面双局](skills/ra2-use/references/setup.md)、[测试方法](skills/ra2-use/SKILL.md) |
| 多个 Agent 各自提交 Plan 或 Session | [配置说明](skills/ra2-use/references/setup.md) |
| 核验已完成的测试或重建报告 | [离线复查](skills/ra2-use/SKILL.md) |
| 预检失败、录像停滞、异常退出或未还原 | [故障排查](skills/ra2-use/references/troubleshooting.md) |

## 本地安装与构建

从源码开发时，在 Windows x64 准备 VS 2022 C++ 工具（x86 和 x64）、Windows SDK、系统 H.264 编解码器、Git、CMake 3.25+、Ninja 和 Python 3.10+。在仓库根目录打开 PowerShell。首次 x86 构建会获取[固定版本的 YRpp 头文件](cmake/YRpp.cmake)。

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

确认两个架构的 CTest、pytest 和 Ruff 均通过。上述测试无需游戏。实机操作前按[使用指南](skills/ra2-use/SKILL.md)单独预检。

## 维护与发布

- 修改控制逻辑时查[术语](GLOSSARY.md)、[架构决策](docs/adr/)和[贡献指南](AGENTS.md)。
- 分开记录合成回归与单机实测。真实录像、日志、转储和备份只留在测试工作区。
- [GitHub Actions](.github/workflows/windows.yml) 在推送 `main` 或手动运行时生成短期构建产物。发布前检查附件内容，推送与 wheel 版本一致的 `vX.Y.Z` 标签后，测试通过后发布 wheel、录像器和 Skill 压缩包。

## 许可证

[GPL-3.0-or-later](LICENSE)，附[署名和来源条款](NOTICE)。另见[第三方说明](THIRD-PARTY-NOTICES.md)和[商标政策](TRADEMARK.md)。
