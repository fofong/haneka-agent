# hooks (samples)

Example shell hooks shipped with the distribution. Nothing here is active until you
register it in `cli-config.yaml` under `hooks:` (see the wire protocol notes in
`cli-config.yaml.example`); user-global `~/.hermes/hooks/` is never touched by the repo.

## post_compaction_replay_cleanup.py

Retention sweeper for a compaction-archive replay index (HANEKA B3b / D3). Pair it with
any `post_compaction` hook that appends rows to an `index.jsonl` (one JSON object per
compaction: `ts`/`epoch`, `session_id`, `old_session_id`, `kind`). On each compaction it
selects transcripts past the grace window via `agent.replay_cleanup.select_replays_to_delete`
and reports them; deletion is opt-in (`HERMES_REPLAY_CLEANUP_APPLY=1`), dry-run by default,
and the hook is fail-open (never blocks compaction).

```yaml
hooks:
  post_compaction:
    - command: '<repo>/hooks/post_compaction_replay_cleanup.py'
      timeout: 10
```

Environment knobs (defaults shown): `HERMES_COMPACTION_INDEX`
(`~/.hermes/state/compaction-archive/index.jsonl`), `HERMES_REPLAY_ARCHIVE_DIR`
(`<index dir>/replays`), `HERMES_REPLAY_GRACE_DAYS` (`7`), `HERMES_REPLAY_CLEANUP_APPLY`
(unset = dry-run). Reports append to `<index dir>/cleanup-report.jsonl`.
