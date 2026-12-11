# Haneka Agent

[English](README.md) · 中文 · [Español](README.es.md) · [اردو](README.ur-pk.md)

**一个基于 Nous Research 的 [Hermes Agent](https://github.com/NousResearch/hermes-agent)（HermesMIT 上游）源码分叉，专注于长期运行可靠性。**

Haneka Agent 基于 MIT 许可的 HermesMIT 上游，并在此基础上持续开发自己的运行时与可靠性能力。主线一句话：**跑几天不炸；炸了能恢复，恢复不重复副作用。**

| 能力         | 模块                                                 | 说明                                                                                                                         |
| ------------ | ---------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| 效果账本     | `agent/effect_ledger.py`                             | 工具级持久效果记录：已执行的外部副作用可查询、可幂等重放，恢复时不重复扣款/发送                                              |
| 步骤写事务   | `hermes_state_step_writes.py`                        | 任务级写幂等（纯附加表）：崩溃恢复后同一逻辑写不会二次落库                                                                   |
| cron 租约    | `cron/job_lease.py`                                  | 附加 `job_leases` 表 + `lease_fence` 戳：错过的 cron 任务由租约持有者恢复，防止双跑                                          |
| 恢复策略     | `cron/resume_policy.py`、`agent/resume_compat.py`    | 错过运行的 `resume_hint` 分类器；来源漂移（receipt provenance drift）的续跑直接拒绝                                          |
| 回放保留策略 | `agent/replay_cleanup.py` + 配置                     | 回放归档保留期可选；post-compaction 清理钩子样例见 [`docs/hooks/`](docs/hooks/README.md)；已结束会话被钉住，归档历史永不被扫 |
| 效果账本观测 | `hermes_cli/web_routers/effect_ledger.py` + 桌面卡片 | 只读 stats 端点 + 桌面只读展示卡                                                                                             |

其余全部是上游 Haneka Agent，原样保留：学习闭环（从经验创建技能、使用中自我改进、FTS5 会话检索）、持久记忆与用户建模、消息网关（Telegram、Discord、Slack、WhatsApp、Signal、Email）与完整终端 UI、内置 cron 调度、隔离子代理与 RPC 工具脚本、以及自由选型的模型路由。

## 安装

Haneka Agent 从本仓库安装（上游一键脚本安装的是 Haneka Agent 上游）：

```bash
# 克隆本仓库后：
uv sync --group dev           # 需要 uv；Python 3.11–3.14
```

使用 `haneka` 命令行；为兼容旧环境，`hermes` 命令（及已弃用的 `hetu` 别名）仍可用：

```bash
haneka                # 交互式 CLI —— 开始对话
haneka model          # 选择 LLM 服务商与模型
haneka tools          # 配置启用的工具
haneka gateway        # 消息网关（Telegram、Discord 等）
haneka desktop        # 构建并启动桌面版
haneka setup          # 完整安装向导
haneka doctor         # 问题诊断
```

## 版本与上游同步

Haneka Agent 保留上游 MIT 许可与版权声明，见 [NOTICE](NOTICE)。上游源码来自 Nous Research 的 HermesMIT；本仓的 fork 说明与验证记录见 [HANEKA.md](HANEKA.md)。

## 文档

- [HANEKA.md](HANEKA.md) —— fork 特有变更与测试状态
- [docs/hooks/](docs/hooks/README.md) —— 随发行版提供的示例 shell 钩子
- [CONTRIBUTING.md](CONTRIBUTING.md) —— 开发环境与贡献指南（上游指南，适用于共享核心）
- [SECURITY.md](SECURITY.md) —— 信任模型与漏洞报告
- 上游参考文档：[hermes-agent.nousresearch.com/docs](https://hermes-agent.nousresearch.com/docs/) —— 核心行为未改动，上游文档原样适用

## 从 OpenClaw / Claude Code / Codex CLI / Cursor 迁移

`haneka setup` 可从这些 agent 导入设置、记忆与技能（对 OpenClaw，还可按你的要求导入 API 密钥）。安装后随时可执行：

```bash
haneka plugins install agent-importers          # 每个 profile 一次
haneka import-agent openclaw                    # 交互式迁移（完整预设）
haneka import-agent openclaw --dry-run          # 预览将迁移内容
haneka import-agent openclaw --migrate-secrets  # 同时导入白名单内 API 密钥
haneka import-agent claude-code                 # 或 codex / cursor
```

## 贡献

欢迎贡献——开发环境、代码风格与 PR 流程见 [CONTRIBUTING.md](CONTRIBUTING.md)。Haneka 特有的设计说明见 [HANEKA.md](HANEKA.md)。

## 许可

MIT —— 见 [LICENSE](LICENSE)（Copyright (c) 2025 Nous Research）。

本项目构建于 MIT 许可的 [Hermes 项目](https://github.com/NousResearch/hermes-agent)（Nous Research）之上。
