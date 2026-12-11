# Changelog

## Versioning & changelog policy

This project does **not** keep a hand-maintained, release-by-release changelog
in this file. The authoritative changelog is:

1. **GitHub Releases** — every release (`v0.4.0` and later) is published with
   release notes listing the user-visible changes, fixes, and upgrade notes
   for that release:
   [https://github.com/fofong/haneka-agent/releases](https://github.com/fofong/haneka-agent/releases)
2. **[HANEKA.md](HANEKA.md)** — records the fork's per-batch diff against the
   upstream Hermes Agent baseline (upstream `v0.23.1`, commit `d1b46d718f`):
   what each batch adds, the versioning scheme, build/test commands, and
   known pre-existing test failures.

Why this split: Haneka Agent is an additive distribution of an actively
developed upstream. Duplicating upstream's change history here would drift and
rot; GitHub Releases is generated at cut time and stays tied to the actual
artifacts, while HANEKA.md stays the single source of truth for "what Haneka
adds on top of upstream".

Release tags (`v0.4.N`) are cut from the `desktop` snapshot branch; `main`
carries the minimal 0.3.x-era tree.

## Current Haneka line (highlights)

Key capabilities on the current Haneka line (details and per-batch mapping in
[HANEKA.md](HANEKA.md); per-release notes in GitHub Releases):

- **Effect ledger** — durable, tool-level records of executed external side
  effects; recovery replays idempotently and never double-charges or
  double-sends (`agent/effect_ledger.py`).
- **Step writes** — task-level write idempotency via an additive state table;
  a crash-recovered logical write never lands twice (`hermes_state_step_writes.py`).
- **Cron job leases** — additive `job_leases` table + `lease_fence` stamp;
  missed cron runs are recovered by the lease holder instead of double-running
  (`cron/job_lease.py`).
- **Resume policy** — `resume_hint` classifier for missed runs; resumes whose
  receipt provenance drifted are refused (`cron/resume_policy.py`).
- **Replay retention** — optional replay-archive retention; finished sessions
  are pinned and archived history is never swept (`agent/replay_cleanup.py`).
- **Task-level git worktree isolation (W1)** — deterministic per-task
  worktree/branch, idempotent acquire, crash-safe reconcile (flag-gated,
  default off; `agent/worktree_isolation.py`).
- **Ops views (D3)** — desktop read-only views for recovery timeline,
  approvals inbox, and cron ledger, plus their read endpoints.
- **Haneka wire protocol** — `X-Haneka-*` headers and `HANEKA_DESKTOP_*` env
  bridge with dual-accept compatibility against legacy names.
- **Data-home isolation** — `HANEKA_HOME` so a Haneka install never shares a
  same-host upstream home; same-host safety guards in uninstaller/launcher.
- **Full Haneka display rebrand** — identity layer, locales, TUI, web
  dashboard, docs site, and plugin catalog display strings unified under the
  Haneka brand (protocol identifiers and the `hermes` CLI name intentionally
  unchanged).
- **Epistemic memory gates** — recalled context carries five-state epistemic
  marks and no longer asserts authority on its own.
