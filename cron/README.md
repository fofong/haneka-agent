# cron

## Resume policy (HANEKA B3b / D2b)

`cron/resume_policy.py` classifies a dead run's failure signature into a closed kind set
(`transient` / `auth` / `rate_limit` / `config` / `context_overflow` / `model_unavailable` /
`unknown`) and returns a resume verdict: `resumable`, a fixed backoff ladder
(60/240/960 s) and `max_attempts: 3`. `unknown` is resumable — an unrecognized signature
gets the benefit of the doubt.

### Where the hint lands

`cron/missed_runs.py::_book_missed` runs the miss text through `classify_failure` and
appends a one-line `resume_hint kind=… resumable=… backoff=60/240/960 attempts=3` to the
`missed ×N` ledger row's detail, so run history shows whether the gap looks retryable.

### Retry execution is NOT dispatched

This module only _annotates_. There is no retry dispatcher wired in: the scheduler's
catch-up path (`catch_up: true`) remains the only automatic re-fire, and it does not read
the hint. A future dispatcher should consume `classify_failure` verdicts (resumable kinds
only, one backoff rung per attempt, stop at `max_attempts`).
