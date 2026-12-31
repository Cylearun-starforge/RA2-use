# ADR 0001 在 RA2-use 统一维护 Agent operator

## 决策

RA2-use 是本工具的唯一仓库。Agent operator、Control DLL、Action executor、Plan、Session、窗口捕获、离线 Verification 和相关测试都在这里维护。需求规格统一放在[本仓库的 GitHub Issues](https://github.com/Cylearun-starforge/RA2-use/issues)。

## 理由

目标是用同一套工具测试不同的 Target mod 和引擎扩展。将游戏内控制和测试场景留在某个 Target mod 的仓库，会让其他使用者依赖该模组的实现。即使只拆分游戏内执行与外部客户端，每次调整 Action 也需要跨仓库协调协议和回归测试。

## 影响

- Target mod 保留原有二进制。一次 QA run 临时部署独立的 Control DLL，退出时清理。
- 调用方在自己的工作区保管真实 Evidence。本仓库用合成数据做回归。
- 源码集中维护与公开发布分别决策。旧开发历史保持私有，公开快照的附件范围和防滥用检查见[贡献指南](../../AGENTS.md)。
