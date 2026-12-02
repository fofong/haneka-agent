# Haneka Agent

English · [中文](README.zh-CN.md) · [Español](README.es.md) · [اردو](README.ur-pk.md)

**A fork of [Hermes Agent](https://github.com/NousResearch/hermes-agent) (Nous Research), focused on long-running agent reliability.**

Haneka Agent builds on the MIT-licensed HermesMIT upstream and develops its own runtime and reliability features. The theme is one sentence: _run for days without exploding; if it explodes, recover without repeating side effects._

| Capability                  | Module                                              | What it gives you                                                                                                                                                                 |
| --------------------------- | --------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Effect ledger               | `agent/effect_ledger.py`                            | Tool-level durable effect records: executed external side effects are queryable and idempotently replayable — recovery never double-charges or double-sends                       |
| Step writes                 | `hermes_state_step_writes.py`                       | Task-level write idempotency (additive table): a crash-recovered logical write never lands twice                                                                                  |
| Cron job lease              | `cron/job_lease.py`                                 | Additive `job_leases` table + `lease_fence` stamp: missed cron runs are recovered by the lease holder instead of double-running                                                   |
| Resume policy               | `cron/resume_policy.py`, `agent/resume_compat.py`   | `resume_hint` classifier for missed runs; resumes whose receipt provenance drifted are refused outright                                                                           |
| Replay retention            | `agent/replay_cleanup.py` + config                  | Optional replay-archive retention; post-compaction cleanup hook sample in [`docs/hooks/`](docs/hooks/README.md); finished sessions are pinned and archived history is never swept |
| Effect-ledger observability | `hermes_cli/web_routers/effect_ledger.py` + desktop | Read-only stats endpoint and a read-only desktop display card                                                                                                                     |

Everything else is upstream Hermes, unchanged: the learning loop (skills created from experience and improved during use, FTS5 session search), persistent memory and user modeling, the messaging gateway (Telegram, Discord, Slack, WhatsApp, Signal, Email) alongside the full terminal UI, built-in cron scheduling, isolated subagents and RPC tool scripts, and bring-your-own-provider model routing.

## Install

Haneka Agent is installed from this repository. (The upstream one-liner installs upstream Hermes.)

```bash
# clone this repository, then:
uv sync --group dev           # requires uv; Python 3.11–3.14
```

Use the `hetu` CLI. The upstream `hermes` command remains available for compatibility:

```bash
hetu                # interactive CLI — start a conversation
hetu model          # choose your LLM provider and model
hetu tools          # configure which tools are enabled
hetu gateway        # messaging gateway (Telegram, Discord, etc.)
hetu desktop        # build & launch the desktop app
hetu setup          # full setup wizard
hetu doctor         # diagnose any issues
```

## Version & upstream sync

Haneka Agent preserves the upstream MIT license and copyright notices; see [NOTICE](NOTICE). The upstream source is HermesMIT by Nous Research. Fork-specific changes and verification notes are documented in [HASU.md](HASU.md).

## Documentation

- [HASU.md](HASU.md) — fork-specific changes and test status
- [docs/hooks/](docs/hooks/README.md) — sample shell hooks shipped with the distribution
- [CONTRIBUTING.md](CONTRIBUTING.md) — development setup and contribution guide (upstream guide; applies to the shared core)
- [SECURITY.md](SECURITY.md) — trust model and vulnerability reporting
- Upstream reference docs: [hermes-agent.nousresearch.com/docs](https://hermes-agent.nousresearch.com/docs/) — core behavior is unchanged, so the upstream docs apply as-is

## Migrating from OpenClaw, Claude Code, Codex CLI or Cursor

`hetu setup` can import your settings, memories and skills from those agents (and, for OpenClaw, API keys when you ask for them). Anytime after install:

```bash
hetu plugins install agent-importers          # once per profile
hetu import-agent openclaw                    # interactive migration (full preset)
hetu import-agent openclaw --dry-run          # preview what would be migrated
hetu import-agent openclaw --migrate-secrets  # also bring allowlisted API keys
hetu import-agent claude-code                 # or codex / cursor
```

## Contributing

Contributions welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, code style, and PR process. Haneka-specific design notes live in [HASU.md](HASU.md).

## License

MIT — see [LICENSE](LICENSE) (Copyright (c) 2025 Nous Research).

Built on the MIT-licensed [Hermes project](https://github.com/NousResearch/hermes-agent) by Nous Research.
