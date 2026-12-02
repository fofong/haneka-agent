"""Task-level git worktree isolation (W1): a durable ``worktree_ledger`` table (same shared
``state.db`` as ``agent/effect_ledger``; WAL, owner pid + process-start liveness) that hands one
deterministic worktree + branch per task id and survives a crash of the holder. Where upstream's
``tools/subagent_worktree`` is a per-child ephemeral tree (uuid-named, archived on finish, wired
into the delegate child-run slot behind ``delegation.worktree_isolation``), this kernel module is
the task-keyed primitive the plan's W1 asks for: the name is a pure function of the task id, so
``acquire`` is idempotent across re-entry and across processes (a re-run hits its own row and its
own tree instead of forking a second one), an interrupted claim is provable dead by the same
owner-liveness stance as ``agent/effect_ledger`` (inability to prove death never rewrites state),
and ``reconcile`` re-admits the ledger to the on-disk truth after a crash — vanished trees become
actionable ``orphan`` rows, untracked trees under our namespace are reported, never deleted
(destructive cleanup requires affirmative proof). ``release`` books the outcome and the cleanup
policy only: a ``clean`` release prunes the tree and safe-deletes (``branch -d``) the branch, so an
unmerged branch is kept for the caller to merge — merging itself is always the caller's decision,
this module never merges. Gated by ``agent.worktree_isolation`` (default off) or
``HERMES_WORKTREE_ISOLATION``; with the gate off every entry point refuses explicitly and upstream
behavior is untouched. Wiring note: the delegate child-run slot
(``tools/delegate_tool_child_run._create_isolated_worktree``) is already occupied by upstream's
own gated mechanism, and layering a second mechanism into the same slot needs an adjudication of
which one wins when both gates are on — deliberately deferred, this increment ships the kernel
module and its fixtures only.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Optional

from hermes_cli._subprocess_compat import (
    harden_git_argv,
    noninteractive_git_env,
    noninteractive_repo_git_env,
)
from hermes_cli.sqlite_util import open_db
from hermes_constants import get_process_hermes_home

logger = logging.getLogger(__name__)
_DB_LOCK = threading.Lock()
_GIT_TIMEOUT = 30.0

# State machine: acquiring -> acquired -> released; ``orphan`` is an actionable row a reconcile
# surfaces (vanished tree or a claim whose owner died mid-flight), never a permission to double-create.
_STATES = ("acquiring", "acquired", "released", "orphan")
_STATUS_CHECK = "('" + "','".join(_STATES) + "')"
# release outcomes. ``clean`` marks the tree prunable (prune happens in release itself); ``dirty``
# and ``failed`` keep tree + branch for inspection. Merging a branch is never this module's call.
_OUTCOMES = ("clean", "dirty", "failed")
_POLICY_FOR_OUTCOME = {"clean": "prune", "dirty": "keep", "failed": "keep"}

_BRANCH_PREFIX = "hasu-task/"
_TREE_PREFIX = "hasu-task-"
# How long a concurrent claimant waits for its in-flight sibling to finish the checkout.
_ACQUIRE_WAIT_SECONDS = 30.0
_POLL_SECONDS = 0.05


class WorktreeIsolationError(RuntimeError):
    """Base: the isolation layer refused, or git said no. Never a partial silent success."""


class WorktreeIsolationDisabled(WorktreeIsolationError):
    """The gate is off: the module must not touch git at all (upstream baseline)."""


class NotAGitRepoError(WorktreeIsolationError):
    """The requested path is not inside a git work tree — there is nothing to isolate."""


class DirtyRepoError(WorktreeIsolationError):
    """The source checkout carries uncommitted work: a task started here would split its changes
    between the main tree and its worktree. Pass ``allow_dirty=True`` to accept the risk.
    """


class UnknownTaskError(WorktreeIsolationError):
    """No ledger row for this task id: nothing was acquired, so there is nothing to release."""


class WorktreeConflictError(WorktreeIsolationError):
    """The ledger row exists but contradicts the request (foreign repo, re-release with a
    different outcome): the earlier booking stands until a human reconciles it."""


class WorktreeInFlightError(WorktreeIsolationError):
    """A live sibling is mid-claim for this task and did not finish within the wait window."""


def _flag(name: str, config_path: tuple[str, str]) -> bool:
    """``HERMES_*`` env wins, else the config gate (default off for every new ledger)."""
    raw = os.environ.get(name)
    if raw is not None:
        return raw.strip().lower() not in {"", "0", "false", "no", "off"}
    try:
        from hermes_cli.config import load_config

        section = (load_config() or {}).get(config_path[0]) or {}
        value = section.get(config_path[1], False)
    except Exception:
        return False
    return (
        value.strip().lower() not in {"", "0", "false", "no", "off"}
        if isinstance(value, str)
        else bool(value)
    )


def worktree_isolation_enabled(config: Optional[dict[str, Any]] = None) -> bool:
    """Read the ``agent.worktree_isolation`` gate (env ``HERMES_WORKTREE_ISOLATION`` overrides;
    default off)."""
    if config is not None:
        value = (config.get("agent") or {}).get("worktree_isolation", False)
        return (
            value.strip().lower() not in {"", "0", "false", "no", "off"}
            if isinstance(value, str)
            else bool(value)
        )
    return _flag("HERMES_WORKTREE_ISOLATION", ("agent", "worktree_isolation"))


def _require_enabled() -> None:
    if not worktree_isolation_enabled():
        raise WorktreeIsolationDisabled(
            "agent.worktree_isolation is off (set HERMES_WORKTREE_ISOLATION or the config gate)"
        )


# --- ledger storage (pure-additive table in the shared state.db) ----------------------------------


def _db_path():
    return get_process_hermes_home() / "state.db"


def _connect() -> sqlite3.Connection:
    return open_db(
        _db_path(),
        db_label="state.db (worktree_isolation)",
        busy_timeout_ms=10_000,
        initialize=_initialize_schema,
    )


def _transaction():
    from hermes_cli.sqlite_util import transaction

    return transaction(_connect(), immediate=True)


def _initialize_schema(conn: sqlite3.Connection) -> None:
    conn.execute(f"""CREATE TABLE IF NOT EXISTS worktree_ledger (
            task_id TEXT PRIMARY KEY,
            repo_root TEXT NOT NULL,
            worktree_path TEXT NOT NULL,
            branch TEXT NOT NULL,
            base_commit TEXT NOT NULL DEFAULT '',
            state TEXT NOT NULL CHECK(state IN
              {_STATUS_CHECK}),
            outcome TEXT NOT NULL DEFAULT '',
            cleanup_policy TEXT NOT NULL DEFAULT '',
            owner_pid INTEGER,
            owner_started_at INTEGER,
            note TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        )""")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_worktree_ledger_state "
        "ON worktree_ledger(state, updated_at)"
    )


def _fetch(conn: sqlite3.Connection, task_id: str) -> Optional[dict[str, Any]]:
    row = conn.execute(
        "SELECT * FROM worktree_ledger WHERE task_id=?", (task_id,)
    ).fetchone()
    return dict(row) if row is not None else None


def _fetch_strict(conn: sqlite3.Connection, task_id: str) -> dict[str, Any]:
    row = _fetch(conn, task_id)
    if row is None:
        raise UnknownTaskError(f"no worktree ledger row for task {task_id!r}")
    return row


# --- deterministic identity --------------------------------------------------------------------------


def branch_for(task_id: str) -> str:
    """Pure function of the task id: ``hasu-task/<slug>-<digest8>``. The slug keeps the branch
    human-recognizable, the digest makes it collision-free — same task id, same branch, forever.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", task_id.lower()).strip("-")[:40]
    digest = hashlib.sha1(task_id.encode("utf-8", "replace")).hexdigest()[:8]
    return f"{_BRANCH_PREFIX}{slug or 'task'}-{digest}"


def worktree_path_for(repo_root: str, task_id: str) -> str:
    """Deterministic tree location: ``<repo>/.worktrees/hasu-task-<slug>-<digest8>`` (the
    ``.worktrees/`` dir is gitignore-kept, same convention as upstream's subagent trees).
    """
    return str(
        Path(repo_root)
        / ".worktrees"
        / f"{_TREE_PREFIX}{branch_for(task_id).split('/', 1)[1]}"
    )


# --- git surface (hardened: unattended git against arbitrary repos, GHSA-7x36-8jrh-v4pw) ------------


def _run_git(
    args: list[str], cwd: str, env: Optional[dict] = None, timeout: float = _GIT_TIMEOUT
) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *harden_git_argv(args)],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        stdin=subprocess.DEVNULL,
        env=env or noninteractive_git_env(),
        check=False,
    )


def _repo_root(path: str) -> Optional[str]:
    candidate = os.path.abspath(os.path.expanduser(str(path)))
    if not os.path.isdir(candidate):
        return None
    try:
        result = _run_git(["rev-parse", "--show-toplevel"], cwd=candidate)
    except Exception:
        return None
    return (result.stdout.strip() or None) if result.returncode == 0 else None


def _head(repo_root: str) -> str:
    result = _run_git(["rev-parse", "HEAD"], cwd=repo_root)
    return result.stdout.strip() if result.returncode == 0 else ""


def _is_dirty(repo_root: str) -> bool:
    result = _run_git(["status", "--porcelain"], cwd=repo_root)
    if result.returncode != 0:
        # Cannot prove clean -> not clean (the effect_ledger stance: unverifiable is actionable).
        return True
    return bool(result.stdout.strip())


def _branch_exists(repo_root: str, branch: str) -> bool:
    return (
        _run_git(
            ["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"], cwd=repo_root
        ).returncode
        == 0
    )


def _worktree_registered(repo_root: str, worktree_path: str) -> bool:
    """True when git still lists *worktree_path* as a worktree of *repo_root* AND the checkout
    exists on disk. Either half alone proves nothing: a pruned ``.git`` pointer leaves a stray
    directory, and ``git worktree list`` keeps naming a directory someone deleted until prune.
    """
    if not os.path.isdir(worktree_path):
        return False
    result = _run_git(["worktree", "list", "--porcelain"], cwd=repo_root)
    if result.returncode != 0:
        return False
    wanted = os.path.normcase(os.path.abspath(worktree_path))
    for line in result.stdout.splitlines():
        if line.startswith("worktree "):
            if (
                os.path.normcase(os.path.abspath(line[len("worktree ") :].strip()))
                == wanted
            ):
                return True
    return False


def _ensure_exclude_entry(repo_root: str) -> None:
    """Best-effort: keep ``.worktrees/`` out of git status via the repo-local
    ``.git/info/exclude`` — deliberately NOT the tracked ``.gitignore``, which would dirty the
    very checkout the dirty-repo gate reads and poison every later acquire."""
    try:
        located = _run_git(["rev-parse", "--git-path", "info/exclude"], cwd=repo_root)
        if located.returncode != 0 or not located.stdout.strip():
            return
        raw = located.stdout.strip()
        exclude = Path(raw) if os.path.isabs(raw) else Path(repo_root) / raw
        existing = (
            exclude.read_text(encoding="utf-8-sig", errors="replace")
            if exclude.exists()
            else ""
        )
        if ".worktrees/" not in existing.splitlines():
            exclude.parent.mkdir(parents=True, exist_ok=True)
            with open(exclude, "a", encoding="utf-8") as f:
                sep = "\n" if existing and not existing.endswith("\n") else ""
                f.write(f"{sep}.worktrees/\n")
    except Exception as exc:
        logger.debug("worktree_isolation: could not update info/exclude: %s", exc)


# --- owner liveness (agent/effect_ledger stance: inability to prove death must not rewrite state) --


def _start_time(pid: int) -> Optional[int]:
    try:
        from gateway.status import get_process_start_time

        return get_process_start_time(pid)
    except Exception:
        return None


def _owner_alive(pid: Any, started_at: Any) -> bool:
    if not pid:
        return False
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    try:
        from gateway.status import _pid_exists

        if not _pid_exists(pid):
            return False
    except Exception:
        return True  # cannot prove death -> assume alive
    current = _start_time(pid)
    if current is None or started_at is None:
        return True
    try:
        from gateway.status import start_time_fingerprints_match

        return start_time_fingerprints_match(started_at, current)
    except (TypeError, ValueError):
        return True


def _owner_stamp() -> tuple[int, Optional[int]]:
    pid = os.getpid()
    return pid, _start_time(pid)


# --- acquire ---------------------------------------------------------------------------------------


def _claim(
    task_id: str, repo_root: str, base_commit: str
) -> tuple[str, Optional[dict[str, Any]]]:
    """Book the ledger row for this task and decide who performs the checkout.

    Returns ``("owned", None)`` when the caller owns an ``acquiring`` row and must create the
    worktree, ``("existing", record)`` when a live worktree already answers this task, or
    ``("wait", None)`` when a live sibling is mid-claim.
    """
    now = time.time()
    pid, started = _owner_stamp()
    with _DB_LOCK, _transaction() as conn:
        row = _fetch(conn, task_id)
        if row is None:
            conn.execute(
                """INSERT INTO worktree_ledger (task_id, repo_root, worktree_path, branch,
                       base_commit, state, owner_pid, owner_started_at, note,
                       created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 'acquiring', ?, ?, '', ?, ?)""",
                (
                    task_id,
                    repo_root,
                    worktree_path_for(repo_root, task_id),
                    branch_for(task_id),
                    base_commit,
                    pid,
                    started,
                    now,
                    now,
                ),
            )
            return "owned", None
        if row["repo_root"] != repo_root:
            raise WorktreeConflictError(
                f"task {task_id} is pinned to {row['repo_root']}, not {repo_root}"
            )
        if row["state"] == "acquired" and _worktree_registered(
            repo_root, row["worktree_path"]
        ):
            return (
                "existing",
                row,
            )  # idempotent re-entry: the tree answers to this task already
        if row["state"] == "acquiring" and _owner_alive(
            row["owner_pid"], row["owner_started_at"]
        ):
            return "wait", None
        # acquired-but-vanished, orphan, released, or a dead claimant: re-claim the same row.
        conn.execute(
            """UPDATE worktree_ledger SET state='acquiring', base_commit=?, owner_pid=?,
                   owner_started_at=?, note='', updated_at=? WHERE task_id=?""",
            (base_commit, pid, started, now, task_id),
        )
        return "owned", None


def _wait_for_sibling(
    task_id: str, timeout: float = _ACQUIRE_WAIT_SECONDS
) -> Optional[dict[str, Any]]:
    """Poll until the in-flight claimant books a terminal-for-claim state; None on timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(_POLL_SECONDS)
        with _DB_LOCK, _transaction() as conn:
            row = _fetch(conn, task_id)
        if row is None:
            raise UnknownTaskError(f"task {task_id} vanished mid-claim")
        if row["state"] == "acquired":
            return row
        if row["state"] in ("released", "orphan"):
            return None  # the sibling failed or gave up: this caller re-claims
        # still 'acquiring' — keep waiting
    return None


def _create_worktree(repo_root: str, task_id: str) -> None:
    branch = branch_for(task_id)
    wt_path = worktree_path_for(repo_root, task_id)
    Path(wt_path).parent.mkdir(parents=True, exist_ok=True)
    _ensure_exclude_entry(repo_root)
    # Self-heal stale registrations first: after a crash that deleted the directory, git still
    # names the path and would refuse a fresh add. prune only drops registrations already missing.
    _run_git(["worktree", "prune"], cwd=repo_root)
    # The checkout runs the repo-named smudge filter; skip when it cannot be neutralized
    # (same fail-closed stance as upstream's subagent_worktree).
    add_env = noninteractive_repo_git_env(repo_root)
    if add_env is None:
        raise WorktreeIsolationError(
            "git filter discovery failed; refusing to create a worktree unhardened"
        )
    if _branch_exists(repo_root, branch):
        # Re-claim after the tree vanished: the branch is the task's durable identity, reuse it.
        args = ["worktree", "add", wt_path, branch]
    else:
        args = ["worktree", "add", wt_path, "-b", branch, "HEAD"]
    result = _run_git(args, cwd=repo_root, env=add_env)
    if result.returncode != 0:
        raise WorktreeIsolationError(
            f"git worktree add failed (exit {result.returncode}): {result.stderr.strip()[:300]}"
        )


def acquire(
    task_id: str, repo_path: str, *, allow_dirty: bool = False
) -> dict[str, Any]:
    """Return the task's isolated worktree record, creating it on first call.

    Deterministic and idempotent: the branch and tree name are pure functions of *task_id*, so a
    re-entry (same process or another) returns the existing record instead of forking a second
    tree. Refuses (raises) when: the gate is off, *repo_path* is not a git work tree, the source
    checkout is dirty (unless *allow_dirty*), the HEAD is unborn, or the row is pinned to another
    repo. A concurrent claimant waits for its sibling's checkout instead of racing it.
    """
    _require_enabled()
    task_id = str(task_id or "").strip()
    if not task_id:
        raise ValueError("task_id must be a non-empty string")
    repo_root = _repo_root(repo_path)
    if repo_root is None:
        raise NotAGitRepoError(f"{repo_path!r} is not inside a git work tree")
    base_commit = _head(repo_root)
    if not base_commit:
        raise WorktreeIsolationError(
            f"{repo_root} has an unborn HEAD — nothing to branch from"
        )
    if not allow_dirty and _is_dirty(repo_root):
        raise DirtyRepoError(
            f"{repo_root} has uncommitted changes; commit/stash them or pass allow_dirty=True"
        )

    kind, existing = _claim(task_id, repo_root, base_commit)
    if kind == "existing" and existing is not None:
        return existing
    if kind == "wait":
        waited = _wait_for_sibling(task_id)
        if waited is not None and waited["state"] == "acquired":
            return waited
        kind, existing = _claim(task_id, repo_root, base_commit)
        if kind == "existing" and existing is not None:
            return existing
        if kind != "owned":
            raise WorktreeInFlightError(
                f"task {task_id}: a live claimant did not finish within "
                f"{_ACQUIRE_WAIT_SECONDS}s"
            )

    # This caller owns the 'acquiring' row: perform the checkout, then book it.
    try:
        _create_worktree(repo_root, task_id)
    except Exception as exc:
        with _DB_LOCK, _transaction() as conn:
            conn.execute(
                "UPDATE worktree_ledger SET state='orphan', note=?, updated_at=? "
                "WHERE task_id=? AND state='acquiring'",
                (f"creation failed: {exc}"[:500], time.time(), task_id),
            )
        raise WorktreeIsolationError(str(exc)) from exc
    with _DB_LOCK, _transaction() as conn:
        conn.execute(
            "UPDATE worktree_ledger SET state='acquired', note='', updated_at=? WHERE task_id=?",
            (time.time(), task_id),
        )
    logger.info(
        "worktree_isolation: acquired %s (branch %s)", task_id, branch_for(task_id)
    )
    with _DB_LOCK, _transaction() as conn:
        return _fetch_strict(conn, task_id)


# --- release ---------------------------------------------------------------------------------------


def _book(task_id: str, **fields: Any) -> dict[str, Any]:
    now = time.time()
    sets = ", ".join(f"{k}=?" for k in fields)
    with _DB_LOCK, _transaction() as conn:
        conn.execute(
            f"UPDATE worktree_ledger SET {sets}, updated_at=? WHERE task_id=?",
            (*fields.values(), now, task_id),
        )
        return _fetch_strict(conn, task_id)


def _prune_clean(record: dict[str, Any]) -> str:
    """Prune a cleanly-released tree: remove the worktree, safe-delete (``-d``, never ``-D``) the
    branch. An unmerged branch survives the delete attempt — merging is the caller's decision.
    """
    repo_root, wt_path, branch = (
        record["repo_root"],
        record["worktree_path"],
        record["branch"],
    )
    if not os.path.isdir(wt_path):
        return "worktree already gone"
    removed = _run_git(["worktree", "remove", "--force", wt_path], cwd=repo_root)
    if removed.returncode != 0:
        return (
            f"worktree kept at {wt_path}: git worktree remove failed: "
            f"{removed.stderr.strip()[:200]}"
        )
    deleted = _run_git(["branch", "-d", branch], cwd=repo_root)
    if deleted.returncode != 0:
        return (
            f"worktree removed; branch {branch} kept — not fully merged into HEAD "
            f"(merge it, then delete): {deleted.stderr.strip()[:200]}"
        )
    return f"worktree removed, branch {branch} deleted"


def release(task_id: str, outcome: str) -> dict[str, Any]:
    """Book the task's terminal outcome and apply the cleanup policy it implies.

    ``clean`` -> policy ``prune``: the worktree is removed and the branch safe-deleted (``git
    branch -d`` refuses an unmerged branch, which is then kept — this module never merges).
    ``dirty``/``failed`` -> policy ``keep``: tree and branch stay untouched for inspection or a
    later merge by the caller. Releasing twice with the same outcome is idempotent; a different
    second outcome is a conflict (the first booking stands).
    """
    _require_enabled()
    if outcome not in _OUTCOMES:
        raise ValueError(f"outcome must be one of {_OUTCOMES}, got {outcome!r}")
    now = time.time()
    with _DB_LOCK, _transaction() as conn:
        row = _fetch(conn, task_id)
        if row is None:
            raise UnknownTaskError(f"no worktree ledger row for task {task_id!r}")
        if row["state"] == "released":
            if row["outcome"] == outcome:
                return row  # idempotent re-release
            raise WorktreeConflictError(
                f"task {task_id} was already released as {row['outcome']!r}; "
                f"refusing to re-book it as {outcome!r}"
            )
        conn.execute(
            """UPDATE worktree_ledger SET state='released', outcome=?, cleanup_policy=?,
                   note='', updated_at=? WHERE task_id=?""",
            (outcome, _POLICY_FOR_OUTCOME[outcome], now, task_id),
        )
        record = _fetch_strict(conn, task_id)
    note = (
        _prune_clean(record)
        if outcome == "clean"
        else f"tree kept at {record['worktree_path']} (branch {record['branch']}) for review"
    )
    record = _book(task_id, note=note)
    logger.info("worktree_isolation: released %s as %s (%s)", task_id, outcome, note)
    return record


# --- status / reconciliation ------------------------------------------------------------------------


def status(task_id: str) -> Optional[dict[str, Any]]:
    """The ledger record for *task_id*, or None when the task was never acquired."""
    with _DB_LOCK, _transaction() as conn:
        return _fetch(conn, task_id)


def list_records(state: Optional[str] = None) -> list[dict[str, Any]]:
    """Every ledger row (or only rows in *state*), oldest first."""
    with _DB_LOCK, _transaction() as conn:
        if state is None:
            rows = conn.execute(
                "SELECT * FROM worktree_ledger ORDER BY created_at"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM worktree_ledger WHERE state=? ORDER BY created_at",
                (state,),
            ).fetchall()
        return [dict(r) for r in rows]


def reconcile(repo_path: Optional[str] = None) -> dict[str, list]:
    """Re-admit the ledger to the on-disk truth after a crash (list + reconcile).

    - ``acquired`` rows whose worktree git no longer lists -> ``orphan`` (``lost``): a re-acquire
      of the same task id reuses the row and the branch.
    - ``acquiring`` rows whose owner is proved dead -> ``orphan`` (``stale``); a live owner is
      never touched, and an unprovable death counts as alive.
    - ``hasu-task-*`` trees on disk with no ledger row -> ``untracked``: reported only, never
      removed — an unbooked tree may hold work nothing can prove is disposable.
    """
    report: dict[str, list] = {"stale": [], "lost": [], "untracked": []}
    with _DB_LOCK, _transaction() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM worktree_ledger WHERE state IN ('acquiring','acquired')"
            )
        ]
    for row in rows:
        if row["state"] == "acquiring":
            if _owner_alive(row["owner_pid"], row["owner_started_at"]):
                continue
            _book(
                row["task_id"],
                state="orphan",
                note="reconcile: claimant died mid-claim",
            )
            report["stale"].append(row["task_id"])
        else:  # acquired
            if _worktree_registered(row["repo_root"], row["worktree_path"]):
                continue
            _book(
                row["task_id"],
                state="orphan",
                note="reconcile: worktree vanished from disk",
            )
            report["lost"].append(row["task_id"])
    roots = {r["repo_root"] for r in list_records()}
    if repo_path:
        root = _repo_root(repo_path)
        if root:
            roots.add(root)
    seen = {r["worktree_path"] for r in list_records()}
    for root in sorted(roots):
        base = Path(root) / ".worktrees"
        if not base.is_dir():
            continue
        for entry in sorted(base.iterdir()):
            if entry.name.startswith(_TREE_PREFIX) and str(entry) not in seen:
                report["untracked"].append(str(entry))
    if any(report.values()):
        logger.info("worktree_isolation reconcile: %s", report)
    return report
