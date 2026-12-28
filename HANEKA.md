# Haneka Agent

Haneka Agent 是 [Hermes Agent](https://github.com/NousResearch/hermes-agent)（Nous Research）的一个**发行版（distribution）**：不改上游核心行为，在其上叠加一组面向**长期运行 agent 可靠性**的增量能力，全部为纯附加（additive）改动——新增表、新增配置项、新增端点，不改上游既有语义。

上游归属保持原样：LICENSE（MIT, Copyright (c) 2025 Nous Research）与上游保持一致，本发行版不重新声明许可。

## 内置能力

围绕「跑几天不炸、炸了能恢复、恢复不重复副作用」这条主线：

| 能力                            | 模块                                                  | 说明                                                                                                                         |
| ------------------------------- | ----------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| 效果账本 (effect ledger)        | `agent/effect_ledger.py`                              | 工具级持久效果记录：已执行的外部副作用可查询、可幂等重放，恢复时不重复扣款/发送                                              |
| 步骤写事务 (step writes)        | `hermes_state_step_writes.py`                         | 任务级写幂等表（纯附加表）：崩溃恢复后同一逻辑写不会二次落库                                                                 |
| cron 租约 (job lease)           | `cron/job_lease.py`                                   | 附加 `job_leases` 表 + `lease_fence` 戳：错过的 cron 任务由持有租约者恢复，防止双跑                                          |
| 恢复策略 (resume policy)        | `cron/resume_policy.py`、`agent/resume_compat.py`     | 错过运行的 `resume_hint` 分类器；来源漂移（receipt provenance drift）的续跑直接拒绝                                          |
| 回放保留策略 (replay retention) | `agent/replay_cleanup.py`、config                     | 回放归档保留期可选；post-compaction 清理钩子样例（`docs/hooks/`）；已结束会话保留被钉住，归档历史永不被扫                    |
| 效果账本观测                    | `hermes_cli/web_routers/effect_ledger.py`、桌面端卡片 | 只读 stats 端点 + 桌面只读展示卡                                                                                             |
| 任务级 worktree 隔离 (W1)       | `agent/worktree_isolation.py`                         | 每任务确定性 worktree+分支（task_id 纯函数命名）：幂等 acquire、outcome 登记 release、崩溃 reconcile 对账；flag 门控默认 off |

## 上游基线与版本

上游基线：`v0.23.1`。版本机制沿用上游 git tag，并以 PEP 440 本地版本段区分本发行版与上游发布；历史 tag 中含早期品牌名段，新发布统一使用 `+haneka.N` 形式。

## 构建与测试

```bash
# 依赖（需要 uv；Python 3.11–3.14）
uv sync --group dev

# 发行版增量测试
NO_PROXY='*' .venv/bin/python -m pytest \
  tests/agent/test_effect_ledger.py tests/agent/test_replay_cleanup.py \
  tests/agent/test_resume_compat.py tests/cron/test_job_lease.py \
  tests/cron/test_missed_resume_hint.py tests/cron/test_resume_policy.py \
  tests/hermes_cli/test_hasu_sessions_defaults.py \
  tests/hermes_cli/test_web_effect_ledger_stats.py \
  tests/hermes_state/test_step_writes.py \
  tests/hermes_state/test_resume_compat_provenance.py -q
```

提交门禁依赖 `just`（lefthook pre-commit 调用 `scripts/check`）。

## 品牌与兼容标识

现名 **Haneka Agent**（出品方 HongYun Lab / 红云实验室）。历史名称（hermes / hetu / hasu）仅保留于三类语境：

- 上游归属与 wire 标识：`hermes_cli.*` 模块名、`HERMES_HOME` 环境变量、`hermes://` 协议串等；
- 运行时兼容标识：退役别名读取（如 `HASU_HOME`）、历史数据目录名、`.hasu-bootstrap-complete` 回执标记、`hasu-task/` 分支前缀；
- 历史 git tag（如 `v0.23.1+hasu.N`）。

新增用户可见文案与产品身份统一使用 Haneka；桌面端数据家为 `HanekaAgent/haneka-home`，对历史数据家在启动时执行一次性 rename 迁移。

## 商业披露：阿里云云大使伙伴链接

桌面端 Settings → API Keys 的 DashScope 卡片在官方文档链接之外，展示一条**已披露**的阿里云云大使伙伴注册链接（`userCode` 标识指向 Haneka），并附披露文案说明「经此注册如产生消费 Haneka 可获推广分成、用户价格不受影响」。

这是发行版的推广返佣渠道（阿里云云大使计划），采用透明披露，不使用暗链或静默追踪；开源用户可直接修改 `apps/desktop/src/app/settings/constants.ts` 移除该链接。
