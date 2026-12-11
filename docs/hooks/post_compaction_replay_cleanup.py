#!/usr/bin/env python3
"""post_compaction replay-cleanup hook SAMPLE (HANEKA B3b / D3).

Observer-style sweeper for a compaction-archive index: on every committed compaction it
selects archived replay transcripts past the grace window and (dry-run by default)
reports what WOULD be deleted. Never blocks, never raises into the kernel: any failure
exits 0 with no output.

Register it in cli-config.yaml (shell hooks), alongside an index-writer hook:

    hooks:
      post_compaction:
        - command: "<repo>/docs/hooks/post_compaction_replay_cleanup.py"
          timeout: 10

Environment knobs:
    HERMES_COMPACTION_INDEX   index.jsonl path   (default ~/.hermes/state/compaction-archive/index.jsonl)
    HERMES_REPLAY_ARCHIVE_DIR replay transcripts (default <index dir>/replays)
    HERMES_REPLAY_GRACE_DAYS  grace window       (default 7)
    HERMES_REPLAY_CLEANUP_APPLY "1" to actually delete (default: dry-run, report only)

Dry-run reports go to ~/.hermes/state/compaction-archive/cleanup-report.jsonl.
"""

import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def main() -> int:
    sys.stdin.read()  # payload consumed and ignored — the index is the source of truth
    from datetime import datetime

    from agent.replay_cleanup import apply_cleanup, select_replays_to_delete

    home = Path(os.path.expanduser(os.environ.get("HERMES_HOME", "~/.hermes")))
    index_dir = Path(
        os.environ.get(
            "HERMES_COMPACTION_INDEX",
            str(home / "state" / "compaction-archive" / "index.jsonl"),
        )
    )
    archive_dir = os.environ.get("HERMES_REPLAY_ARCHIVE_DIR") or None
    grace_days = float(os.environ.get("HERMES_REPLAY_GRACE_DAYS", "7"))
    apply = os.environ.get("HERMES_REPLAY_CLEANUP_APPLY", "") == "1"

    selection = select_replays_to_delete(
        index_dir, datetime.now(), grace_days, archive_dir=archive_dir
    )
    results = apply_cleanup(selection, dry_run=not apply)
    report = index_dir.parent / "cleanup-report.jsonl"
    report.parent.mkdir(parents=True, exist_ok=True)
    with report.open("a", encoding="utf-8") as f:
        f.write(
            json.dumps(
                {
                    "ts": datetime.now().isoformat(timespec="seconds"),
                    "dry_run": not apply,
                    "deleted": sum(1 for _p, ok in results if ok),
                    "candidates": [str(p) for p, _ok in results],
                },
                ensure_ascii=False,
            )
            + "\n"
        )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ImportError as exc:
        # Environment incompatibility (missing agent.replay_cleanup, bad PYTHONPATH): still
        # fail-open with exit 0 so compaction is never blocked, but say so on stderr instead
        # of vanishing silently — a misconfigured hook must be diagnosable, not invisible.
        print(
            "post_compaction_replay_cleanup: import failed, hook skipped (fail-open): "
            f"{type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        sys.exit(0)
    except Exception:
        sys.exit(0)  # fail-open: a sweeper must never break compaction
