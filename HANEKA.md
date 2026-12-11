> **品牌注记（BRAND-002，2026-12-02；2026-12-11 修订）**：本产品现名 **Haneka Agent**（出品方 HongYunLab / 红云实验室）。文中 **hasu** 指前作生产线、**Hermes / Nous Research** 指上游框架及其作者，均为洁净室/来源声明语境的必要事实性提及，不作机械替换；历史 git tag（`v0.23.1+hasu.N` 等）与运行时兼容标识（`hasu-task/` 分支前缀、`HASU_HOME` 退役别名读取、`.hasu-bootstrap-complete` 回执）为技术标识，保留。原 `HASU.md` 已更名为本文件 `HANEKA.md`。

# Haneka Agent

hasu 是 [Hermes Agent](https://github.com/NousResearch/hermes-agent)（Nous Research）的一个
**发行版（distribution）**：不改上游核心行为，在其上叠加一组面向**长期运行 agent 可靠性**的
增量能力，全部为纯附加（additive）改动——新增表、新增配置项、新增端点，不改上游既有语义。

上游是什么就是什么：LICENSE（MIT, Copyright (c) 2025 Nous Research）与上游保持一致，hasu
不重新声明许可。

## hasu 内置能力

围绕"跑几天不炸、炸了能恢复、恢复不重复副作用"这条主线：

| 能力                            | 模块                                                  | 说明                                                                                                                         |
| ------------------------------- | ----------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| 效果账本 (effect ledger)        | `agent/effect_ledger.py`                              | 工具级持久效果记录：已执行的外部副作用可查询、可幂等重放，恢复时不重复扣款/发送                                              |
| 步骤写事务 (step writes)        | `hermes_state_step_writes.py`                         | 任务级写幂等表（纯附加表）：崩溃恢复后同一逻辑写不会二次落库                                                                 |
| cron 租约 (job lease)           | `cron/job_lease.py`                                   | 附加 `job_leases` 表 + `lease_fence` 戳：错过的 cron 任务由持有租约者恢复，防止双跑                                          |
| 恢复策略 (resume policy)        | `cron/resume_policy.py`、`agent/resume_compat.py`     | 错过运行的 `resume_hint` 分类器；来源漂移（receipt provenance drift）的续跑直接拒绝                                          |
| 回放保留策略 (replay retention) | `agent/replay_cleanup.py`、config                     | 回放归档保留期可选；post-compaction 清理钩子样例（`docs/hooks/`）；已结束会话保留被钉住，归档历史永不被扫                    |
| 效果账本观测                    | `hermes_cli/web_routers/effect_ledger.py`、桌面端卡片 | 只读 stats 端点 + 桌面只读展示卡                                                                                             |
| 任务级 worktree 隔离 (W1)       | `agent/worktree_isolation.py`                         | 每任务确定性 worktree+分支（task_id 纯函数命名）：幂等 acquire、outcome 登记 release、崩溃 reconcile 对账；flag 门控默认 off |

## 与上游的差异（按批次分组）

上游基线：`v0.23.1`（commit `d1b46d718f`，即 `f65e65a147^`）。

### B0 — 品牌

- `f65e65a147` branding: add Haneka Agent desktop variant

### B1 — 上游端口移植与通道 rework

- `c6460d3a19` port: cron 投递 token 解析不到目标时记日志
- `b05f8efccc` port: llama-server overflow 模式、gemini fallback 模型、WhatsApp SOCKS 代理
- `cc3fe8ae8e` rework: MarkdownV2 独立发送前配平未闭合 code span
- `050d318098` rework: `TELEGRAM_PROXY_FALLBACK` 独立发送的第二出口
- `3b14b33843` rework: `/panel` 快捷回复键盘 + `/poll` 原生投票（配置驱动）
- `ecf7539fc8` rework: `TELEGRAM_PROXY_FALLBACK` 仅在显式设置时启用

### B2 — 可靠性核心（merge `1f2689b503`）

- `452018fdfd` feat(agent): 持久化工具级效果账本
- `722dbf0035` feat(state): step_writes 任务级写幂等（纯附加表）
- `716f0efee7` feat(cron): D2a job lease——附加 `job_leases` 表 + `lease_fence` 戳

### B3a — 恢复兼容与保留钉（merge `5d879fefb5`）

- `368a4f0e08` feat(resume): 拒绝 receipt 来源漂移的续跑
- `36a73b275e` feat(config): 钉住已结束会话保留期，归档历史永不被扫

### B3b — 恢复策略与回放保留（first-parent）

- `454d3cf915` feat(cron): D2b resume policy 分类器 + 错过行 `resume_hint`
- `46f16b83e1` feat(agent): D3 回放归档保留选择器 + post_compaction 清理钩子样例

### B4 — 桌面 hasu 变体（merge `990fd8c963`）

- `60263fd351` feat: deep-link scheme 与 build stamp 走 hasu 变体
- `5c95a41611` feat: 用户可见中文文案 rebrand 为 hasu
- `5a945643a6` feat: 效果账本 stats 端点 + 桌面只读卡片

### B6 — 开源准备

- `tools/leak-scan.py` 全树泄露扫描器（见下）

### W1 — 任务级 git worktree 隔离（`1faea83884`）

- `agent/worktree_isolation.py`：纯附加 `worktree_ledger` 表（共享 `state.db`）。每任务
  确定性 worktree+分支（分支名是 task_id 的纯函数），acquire 幂等（同进程/跨进程重入命中
  自己的行与树，不另开第二棵树）、并发认领者等待而非抢跑、release 只登记 outcome 与清理策略
  （clean 移除树并 `branch -d` 安全删分支——未合并分支保留，合并永远是调用方的决定）、
  reconcile 崩溃对账（消失的树与死认领者转 orphan 可行使行，未登记的树只上报不删除）。
  门控 `agent.worktree_isolation` / `HERMES_WORKTREE_ISOLATION`，默认 off，门 off 时所有
  入口显式拒绝，上游行为零改动。与上游 `tools/subagent_worktree`（每子代理临时树）互补；
  delegate 子代理执行槽位已被上游自带门控机制占用，接线留待后续裁决，本增量只交付内核模块。

## 版本

上游版本机制为 git tag：`v0.23.1` 正式版 + `v0.23.1+canary.<UTC时间戳>` 构建元数据
（`pyproject.toml` 的 `version = "0.0.0"` 只是占位，真实版本由安装 stamp / `git describe`
提供）。hasu 沿用同一机制，不发明新方案：

> **hasu 版本：`v0.23.1+hasu.1`** —— 基于上游 `v0.23.1`（`d1b46d718f`）的 hasu 分支首个发布，
> 分支 tip 以 tag `v0.23.1+hasu.1` 标记。

## 构建与测试

```bash
# 依赖（需要 uv；Python 3.11–3.14）
uv sync --group dev

# hasu 定向测试（B0~B4 全部新增测试，118 项，本机全绿）
NO_PROXY='*' .venv/bin/python -m pytest \
  tests/agent/test_effect_ledger.py tests/agent/test_replay_cleanup.py \
  tests/agent/test_resume_compat.py tests/cron/test_job_lease.py \
  tests/cron/test_missed_resume_hint.py tests/cron/test_resume_policy.py \
  tests/hermes_cli/test_hasu_sessions_defaults.py \
  tests/hermes_cli/test_web_effect_ledger_stats.py \
  tests/hermes_state/test_step_writes.py \
  tests/hermes_state/test_resume_compat_provenance.py -q
```

提交门禁依赖 `just`（lefthook pre-commit 调用 `scripts/check`）；本机若无
Homebrew，可从 GitHub releases 取 `just-*-aarch64-apple-darwin.tar.gz` 放入 `~/.local/bin`。

## 已知预存测试失败（非 hasu 引入）

以下失败在上游基线上同样存在，测试文件与被测代码均未被 hasu 改动：

1. **hermes_state 修复集群 — 本机环境不兼容**
   `pytest tests/hermes_state/ -k repair` 在本机（macOS，sqlite 3.53.1）约
   41 failed / 124 passed / 9 skipped / 1 error。典型症状：`repair_state_db_schema`
   返回 `repaired=False`。复现：`uv sync --group dev` 后直接跑上述命令即可。
2. **cron SSRF 测试 — 系统代理干扰**
   `tests/cron/test_monitor_url_ssrf.py` 4 failed / 1 passed。根因：macOS 系统级
   HTTP/HTTPS 代理（127.0.0.1:1082）劫持测试夹具的本地回环请求，报
   "did not receive a response"。复现条件：系统代理开启时直接跑即失败；
   `NO_PROXY='*' pytest tests/cron/test_monitor_url_ssrf.py` 5/5 通过。

## 开源卫生

- 全树泄露扫描：`python3 tools/leak-scan.py`（内网 IP/主机名/用户名/域名/钥匙串
  service/token 前缀正则集；按 `f65e65a147..HEAD` diff 区分「上游原有」与「hasu 新增」，
  hasu 新增命中即退出码 1）。**当前结果（2026-11-17 HEAD 实测）：hasu 新增 0 命中，
  exit 0**；上游原有命中为测试夹具中的假 key 与示例内网 IP（1697 条，仅记录不卡门）。
  旧报告 `evidence/b6/B6-OPENSOURCE.md` 是 2026-11-15 基线，不得引用为当前状态。
- **公开品牌域名裁决（2026-11-17）**：品牌域名（反馈端点 `https://hongyun.dev/hasu/api/v1`、
  水印 `HongYun.Dev`）为公开资产，扫描器不再 gate；内部基建域名维持 gated。
  带理由的逐文件豁免见 `tools/leak-scan.py::ALLOWLIST`。
- 内部运维/验收文档（control-api 部署、公网服务清单、设置验收）**不入发布树**，
  已移至仓外 `evidence/internal/`（含公网 VPS/内网主机细节，禁止回流仓内）。
- git 历史作者字段仍含本机身份（本机用户名+主机名拼合邮箱 ×33、内部域名邮箱 ×31，
  明文清单见仓外巡检记录），**发布前必须** filter-repo mailmap 改写或 squash 导出
  发布树（保留上游 MIT 归属）；仓 local user.email 已改
  `haneka-agent@users.noreply.github.com` 阻断新增提交继续泄露。
- LICENSE：上游 MIT，未改动。

## 全面改貌终态（2026-11-17，Hermes→Haneka 显示层改貌完成）

- **数据家隔离**：`HANEKA_HOME` 为 `HERMES_HOME` 之上的 Haneka 别名；`haneka_entry.py`
  入口钉死 `HANEKA_HOME=~/.hasu`，未显式钉家而回退默认 `~/.hermes` 时告警
  （`HASU_QUIET_HOME_FALLBACK` 可静音）。桌面端 userData/appId 全链 Haneka 化。
- **product-identity.cjs**：全部变体（default/light/bundled/hasu）display/kebab/
  pascal/scheme/cliName 均为 Haneka 系；本仓不再产出名为 Hermes 的产品。
  Store 发布身份（证书主体）保留原值。
- **显示层**：引擎/CLI/tests/skills/plugins/website/plugin-catalog/locales/
  ui-tui/web/desktop 的独立 "Hermes" 全部改为 "Haneka"（"Hermes Agent"→"Haneka Agent"）。
- **有意保留（防误改清单，勿再扫）**：
  1. wire/协议串：`hermes://`、`x-hermes-*` 头、`HERMES_HOME` 环境变量本体、
     `hermes_cli.*` 模块名、`hermes.exe`/`hermes` CLI 命令名（README 钉死）；
  2. 唤醒词 "Hey Hermes"（音频模型匹配串，非显示串）；
  3. 供应商标注 "Hermes Labs"/"Nous Research"（事实出处）；
  4. 标识符：`HermesCLI`/`HermesGateway` 等类名（重命名=行为重构，超出改貌范围）；
  5. 上游仓库 URL 与小写路径夹具（通用路径解析测试）。
- **同机红线**：uninstaller/launcher 只操作 Haneka 路径（`HanekaAgent` userData、
  `Programs/Haneka Agent`），对上游 Hermes.app/Hermes.exe 的引用是防御性识别，必须保留。
- **验证基线**：electron vitest 50 败（基线 56，归一集合差为空）；pytest 尾部
  集合差为空且修复 15 个参数变体；tsc/py_compile/json/yaml 全绿。

## 开源整改批次 A–E + 数据家改名（2026-11-17，审计→修复→合并完成）

六路子代理审计后按批次修复并全部合入 `hasu`：

- **A 泄露卫生**：内部文档移出发布树、leak-scan 脱敏+白名单、仓内 git 身份改
  `haneka-agent@users.noreply.github.com`。leak-scan exit 0（hasu_new=0）。
- **B 测试漂移**：双重替换缺陷（"Haneka Agent Agent"）全仓清零、畸形文案按 git
  原文恢复、`x-hasu-*` 头断言、i18n 键再生成、bundle 夹具补 product-identity 链。
  electron 套件 49 败→12 败（全部为 realpath/ps-argv 环境桶）。
- **C 发布链**：`hasu` 入口移入包内（`hermes_cli.haneka_entry`，干净 editable 安装
  `hasu --help` exit 0）；publish 只认 R2（无 `CLOUDFLARE_R2_PUBLIC_URL` 即
  fail build，getter 调用时读 env——合并后修复 `c4aad04b6b`）；runner 全量映射
  GitHub-hosted；`vX.Y.Z+hasu.N` tag 方案（PEP440 local 段）。
- **D 文档配套**：docusaurus/SECURITY/COC/CHANGELOG/THIRD_PARTY_LICENSES（6 个
  copyleft 可选依赖登记）/issue 模板；网站安装命令改占位仓 git clone 流程；
  匈牙利语 9 处格粘连修复 + `scripts/check_locale_gluing.py` 巡检器。
- **E 品牌资产**：74 个二进制资产（MSIX 磁贴/icns/ico）以 Haneka 云标志重生成并
  vision 逐一核验；bootstrap-installer Haneka 化；`.hermes-bootstrap-complete` →
  `.hasu-bootstrap-complete` 全仓协议同步。
- **数据家改名**：桌面私有数据家 `HanekaAgent/hermes-home` → `hasu-home`，启动时
  一次性 rename 迁移（HANEKA_HOME 显式钉家时跳过；rename 失败大声报错不开空家）。

### 发布前待办（公开仓/首个 release 前必须处理）

1. **git 历史重写**：历史提交仍含本机邮箱，公开前 `git filter-repo` 重写作者
   （新提交已用 noreply 身份）。
2. **占位仓替换**：`fofong/haneka-agent`（canary-release.yml 守卫、
   package.json、docusaurus、SECURITY）发布前改为实际公开仓。
3. `security@hongyun.dev` 邮箱实际开通（SECURITY.md 已引用）。
4. Cargo.toml `authors` 仍为 Nous Research（署名口径待产品裁决）。
5. installer 前端 UI 文案（progress/success/update.rs）残留 Hermes 措辞。
6. `official-domains.md` 整页与 website「built by Nous Research」归属文案待品牌裁决。
7. `scripts/generate_icons.py` 仍从旧 nous-girl 母版生成图标（repo-guards check-icons
   会对新资产报 diff），上游图标管线待改造。
8. `.hasu-bootstrap-complete` 未加旧标记回退读：存量安装的旧标记不被识别（可
   能触发重装检测），发布前决定兼容读或接受。
9. docker.yml `IMAGE_NAME=nousresearch/hermes-agent` 及 update/doctor 的 docker
   pull 镜像名仍指上游。
10. termux aarch64 两条 workflow 腿被映射为 x64 runner，如需原生 arm 改
    `ubuntu-24.04-arm`。
11. **商业字体授权**：`web/public/fonts/` 7 个字体（Blaze Type Collapse、Pangram
    Pangram Mondwest / Rules Compressed / Rules Expanded）随渲染层与登录页再分发，
    仓内无授权凭证。发布前二选一：买断 webfont 授权并把发票放 `licenses/fonts/`
    （观感零变化，推荐），或换 OFL 字形（零成本，wordmark 与仪表显示字会变）。
    台账 `FRONTEND_ASSET_LICENSES.md`，门禁 `scripts/check-frontend-licenses.py
--strict` 在发布构建前拦截。
12. **署名口径（运行态）**：macOS「关于」面板与 Windows 发布者仍写 Nous Research
    （`apps/desktop/electron/main.ts:1813`、`product-identity.cjs:98`、
    `scripts/set-exe-identity.mjs:91`）。改 Windows 发布者需 hasu 自己的代码签名证书。

## 商业化披露资产 — 阿里云云大使伙伴链接

- **是什么**：桌面端 Settings → API Keys 的 DashScope 卡片在官方 docs 链接之外，
  额外展示一条**已披露**的阿里云云大使伙伴注册链接（`userCode=ze7afgqu` 标识 Haneka），
  附披露文案说明「经此注册如产生消费 Haneka 可获推广分成、用户价格不受影响」。
- **为什么**：Haneka 发行版的推广回血渠道（阿里云云大使计划，新用户消费返佣上限 35%，
  关联期 90 天，提现走绑定支付宝）。维护方 2026-11-16 拍板「透明披露式」，
  拒绝暗链/静默追踪（违反社区规范与云大使条款的风险不可接受）。
- **落点**：
  - `apps/desktop/src/app/settings/constants.ts` — `DASHSCOPE_` 组 `affiliateUrl` 字段（唯一 URL 源）
  - `apps/desktop/src/app/settings/credential-key-ui.tsx` — `CredentialAffiliateLink` 组件（链接+披露文案，随卡片展开）
  - `apps/desktop/src/i18n/{types,en,zh,zh-hant_settings}.ts` — `affiliateKey`/`affiliateNote` 词条（其余 locale 回落英文）
  - `website/docs/integrations/providers.md` + zh-Hans 镜像 — 推广披露 tip
  - 回归测试：`providers-settings.test.tsx` 「shows a disclosed affiliate link on the DashScope card」
- **不解决什么**：不做运行时开关（affiliate URL 是发行版品牌资产，开源用户可直接改
  `constants.ts` 移除）；不覆盖 token-plan/Coding Plan 卡片（无独立卡）；不做 CLI/onboarding 展示。
- **合规底线**：链接可见、标识明示、有官方链接并列可替代、披露文案三语齐备。
