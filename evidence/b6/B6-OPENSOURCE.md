# B6 开源卫生自查报告（hasu agent）

日期：2026-11-15（Asia/Hong_Kong）
分支：`hasu-b6`（基于 `hasu` @ `990fd8c963`）
上游基线：`v0.23.1`（commit `d1b46d718f` = `f65e65a147^`）

## 1. 全树泄露扫描

工具：`tools/leak-scan.py`（本批新增，commit `100091f454`）。

正则集（8 类）：内网 IP 段（`192.168.x.x`、`10.66.x.x`）、内部主机名（`host**`/`vps**`
系列 4 个）、内部用户名（3 个）、内部域名（2 个）、钥匙串 service 名
（内部域名前缀的 `com.*` service 及引用内部 token 的 `security find-generic-password -s`）、
token 前缀（`cfat_…`、`sk-…`，要求前缀后 ≥6/8 位实体字符以压噪声）。
排除：`.git`、`node_modules`、`.venv` 等目录、二进制文件（首 8KB 含 NUL）、扫描器自身源文件。
命中一律脱敏输出（保留前 4 字符）。

归因方法：命中行若出现在 `f65e65a147..HEAD` 的 diff 新增行中，或所在文件不存在于基线
（`git ls-tree`），记为 **hasu_new**（发布门，命中即 exit 1）；否则记为
**upstream_preexisting**（仅列清单，不失败；`--strict` 可一并失败）。

### 结果（全树，base=f65e65a147）

| 指标                   | 数值     |
| ---------------------- | -------- |
| 总命中                 | 1716     |
| **hasu_new（发布门）** | **0** ✅ |
| upstream_preexisting   | 1716     |

按模式：`internal-ip-192` 180（全部上游）、`token-sk` 1536（全部上游）；
内部主机名 / 用户名 / 域名 / 钥匙串 service / `cfat_` / `10.66.x.x` **全树零命中**（含上游）。

上游原有命中构成（完整脱敏清单见 `leak-scan-b6.json`）：

| 位置                                               | 数量 | 性质                                                        |
| -------------------------------------------------- | ---- | ----------------------------------------------------------- |
| `tests/**`                                         | 1576 | 测试夹具假 key（`sk-…` 形测试串）与示例内网 IP              |
| `website/**`                                       | 42   | 文档示例                                                    |
| `apps/**`                                          | 38   | 桌面端测试夹具（回环/内网 IP 用例）                         |
| `agent/**`                                         | 20   | 凭据模块 docstring/示例中的 `sk-ant-…` 形串                 |
| `optional-skills`、`skills`、`evals` 等            | 24   | 第三方教程引用（vllm/FSDP/unsloth 文档里的 192.168 示例等） |
| `.env.example`、`plugin-catalog`、`plugins/*.yaml` | 4    | 配置示例占位                                                |

结论：**hasu 新增内容零泄露**；上游原有命中均为假密钥/示例 IP，无真实凭据或内部资产标识。

### 门禁有效性自测

植入含内部主机名 + `sk-` 串的临时文件后重扫：`hasu_new: 2`、exit 1（正确拦截）；
删除后复扫：`hasu_new: 0`、exit 0。

## 2. LICENSE 确认

上游 `LICENSE` 为 MIT（Copyright (c) 2025 Nous Research），`pyproject.toml`
`license = "MIT"` 一致。**未做任何改动**，hasu 不重新声明许可。

## 3. 版本标记

仓库现有机制：git tag `v0.23.1`（正式版）+ `v0.23.1+canary.<UTC>`（构建元数据）；
`pyproject.toml` version 为 `0.0.0` 占位（真实版本走安装 stamp / `git describe`）。
沿用该机制：在 `hasu-b6` tip 打本地 tag **`v0.23.1+hasu.1`**（未 push），并在 `HASU.md` 声明。

## 4. 测试基线（本机实测）

- hasu 定向测试（B0~B4 全部新增测试文件，10 个文件）：**118 passed**（`NO_PROXY='*'`）。
- 预存失败 1：hermes_state 修复集群 `pytest tests/hermes_state/ -k repair` →
  41 failed / 124 passed / 9 skipped / 1 error（本机 macOS + sqlite 3.53.1 环境不兼容；
  测试文件与被测代码 hasu 未触碰）。
- 预存失败 2：`tests/cron/test_monitor_url_ssrf.py` → 4 failed / 1 passed；根因是 macOS
  系统代理（127.0.0.1:1082）劫持测试夹具请求；`NO_PROXY='*'` 下 5/5 通过。
  两集群在基线上同样失败（相关代码不在 hasu diff 内），非 hasu 引入。

## 5. 待人工决策项

1. **仓库名与 org**：发布到哪个 org、仓库叫什么（hasu-agent / hermes-hasu / …）——未定，未 push。
2. **推送时机**：`hasu-b6` 全部 commit 与 tag 均只在本地；合并回 `hasu` 与 push 需人工批准。
3. **上游原有命中处置**：1716 条均为假 key/示例，建议保留不动；若要更严可另行脱敏，但会动上游文件，违背"不改上游"约束，需单独授权。
4. **`--strict` 是否入 CI**：当前发布门只卡 hasu_new；若 CI 想连上游命中一起卡，需先做上游脱敏。
5. **`just` 依赖**：pre-commit 门禁需要 `just`（本机从 GitHub releases 装 1.59.0 到 `~/.local/bin`）；CI 镜像需预装。

## 6. 本批交付

- `tools/leak-scan.py`（commit `100091f454`）
- `HASU.md`（发行版文档）
- `evidence/b6/B6-OPENSOURCE.md`（本报告）+ `evidence/b6/leak-scan-b6.json`（脱敏全清单）
- tag `v0.23.1+hasu.1`
