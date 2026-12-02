"""Tests for task-level git worktree isolation (agent/worktree_isolation.py).

All fixtures are synthetic git repos in tmp dirs — fully offline and deterministic. Coverage:
gate default-off, deterministic naming, acquire idempotency (same process and cross-process),
concurrent double-acquire, the crash-reconcile paths (vanished tree, dead claimant mid-claim),
release cleanup policy (clean prunes + safe-deletes the branch, unmerged branch survives -d,
dirty/failed keep everything), and the mandated counter-examples: non-git directory, dirty repo,
unborn HEAD, unknown task, conflicting re-release, foreign-repo pin conflict.
"""

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from agent import worktree_isolation as wi


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    """Isolated state.db per test + the gate env cleared (each test pins it explicitly)."""
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setattr(wi, "_db_path", lambda: home / "state.db")
    monkeypatch.delenv("HERMES_WORKTREE_ISOLATION", raising=False)
    yield


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("HERMES_WORKTREE_ISOLATION", "1")


@pytest.fixture
def repo(tmp_path):
    """A committed synthetic git repo."""
    root = tmp_path / "repo"
    root.mkdir()

    def git(*args):
        return subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, check=True
        )

    git("init", "-b", "main")
    git("config", "user.name", "w1-test")
    git("config", "user.email", "w1-test@example.invalid")
    git("config", "commit.gpgsign", "false")
    (root / "hello.txt").write_text("hello\n", encoding="utf-8")
    git("add", "hello.txt")
    git("commit", "-m", "initial")
    return root


def _git(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, check=False
    )


def _branch_exists(root, branch):
    return (
        _git(root, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}").returncode
        == 0
    )


def _worktree_count(root):
    out = _git(root, "worktree", "list").stdout
    return len([ln for ln in out.splitlines() if ln.strip()])


def _dead_pid():
    """A pid that is certainly dead: a reaped child of this process."""
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


# --- gate ------------------------------------------------------------------------------------------


def test_default_off(monkeypatch):
    assert wi.worktree_isolation_enabled() is False
    assert wi.worktree_isolation_enabled(config={}) is False
    assert (
        wi.worktree_isolation_enabled(config={"agent": {"worktree_isolation": "on"}})
        is True
    )


def test_acquire_refuses_when_gate_off(repo):
    with pytest.raises(wi.WorktreeIsolationDisabled):
        wi.acquire("t1", str(repo))


def test_env_gate_on(repo, on):
    assert wi.worktree_isolation_enabled() is True


# --- deterministic identity --------------------------------------------------------------------------


def test_branch_naming_is_deterministic_and_collision_free():
    assert wi.branch_for("Task/42") == wi.branch_for("Task/42")
    assert wi.branch_for("task-42") != wi.branch_for("task-43")
    assert wi.branch_for("!!!").startswith("hasu-task/task-")
    assert wi.worktree_path_for("/r", "t1").endswith(
        wi.branch_for("t1").split("/", 1)[1]
    )
    assert "/.worktrees/hasu-task-" in wi.worktree_path_for("/r", "t1")


# --- acquire ---------------------------------------------------------------------------------------


def test_acquire_creates_worktree_and_branch(repo, on):
    rec = wi.acquire("task-7", str(repo))
    assert rec["state"] == "acquired"
    assert rec["branch"] == wi.branch_for("task-7")
    assert rec["worktree_path"] == wi.worktree_path_for(str(repo), "task-7")
    assert os.path.isdir(rec["worktree_path"])
    assert _branch_exists(repo, rec["branch"])
    assert (Path(rec["worktree_path"]) / "hello.txt").exists()
    assert (wi.status("task-7") or {})["state"] == "acquired"


def test_acquire_idempotent_same_process(repo, on):
    first = wi.acquire("task-7", str(repo))
    second = wi.acquire("task-7", str(repo))
    assert second["worktree_path"] == first["worktree_path"]
    assert second["branch"] == first["branch"]
    assert _worktree_count(repo) == 2  # main checkout + the one task tree
    assert len(wi.list_records()) == 1


def test_concurrent_double_acquire_yields_one_tree(repo, on):
    results, errors = [], []

    def worker():
        try:
            results.append(wi.acquire("race-1", str(repo)))
        except Exception as exc:  # surfaced via errors for assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors, errors
    assert len(results) == 2
    assert results[0]["worktree_path"] == results[1]["worktree_path"]
    assert all(r["state"] == "acquired" for r in results)
    assert _worktree_count(repo) == 2
    assert len(wi.list_records()) == 1


# --- counter-examples --------------------------------------------------------------------------------


def test_acquire_non_git_dir_raises(tmp_path, on):
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(wi.NotAGitRepoError):
        wi.acquire("t1", str(plain))


def test_acquire_dirty_repo_raises_then_allow_dirty(repo, on):
    (repo / "loose.txt").write_text("uncommitted\n", encoding="utf-8")
    with pytest.raises(wi.DirtyRepoError):
        wi.acquire("t1", str(repo))
    rec = wi.acquire("t1", str(repo), allow_dirty=True)
    assert rec["state"] == "acquired"


def test_acquire_unborn_head_raises(tmp_path, on):
    empty = tmp_path / "empty-repo"
    empty.mkdir()
    subprocess.run(
        ["git", "init", "-b", "main"], cwd=empty, check=True, capture_output=True
    )
    with pytest.raises(wi.WorktreeIsolationError):
        wi.acquire("t1", str(empty))


def test_acquire_foreign_repo_pin_conflict(repo, tmp_path, on):
    other = tmp_path / "other"
    other.mkdir()
    subprocess.run(
        ["git", "init", "-b", "main"], cwd=other, check=True, capture_output=True
    )
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@x",
            "commit",
            "--allow-empty",
            "-m",
            "seed",
        ],
        cwd=other,
        check=True,
        capture_output=True,
    )
    wi.acquire("t1", str(repo))
    with pytest.raises(wi.WorktreeConflictError):
        wi.acquire("t1", str(other))


# --- release ---------------------------------------------------------------------------------------


def test_release_clean_prunes_tree_and_branch(repo, on):
    rec = wi.acquire("task-7", str(repo))
    out = wi.release("task-7", "clean")
    assert out["state"] == "released"
    assert out["outcome"] == "clean"
    assert out["cleanup_policy"] == "prune"
    assert not os.path.isdir(rec["worktree_path"])
    assert not _branch_exists(repo, rec["branch"])  # branch == HEAD, safe -d succeeds


def test_release_clean_keeps_unmerged_branch(repo, on):
    rec = wi.acquire("task-7", str(repo))
    wt = Path(rec["worktree_path"])
    (wt / "work.txt").write_text("real work\n", encoding="utf-8")
    _git(wt, "add", "work.txt")
    _git(wt, "-c", "user.name=w1", "-c", "user.email=w1@x", "commit", "-m", "task work")
    out = wi.release("task-7", "clean")
    assert not os.path.isdir(rec["worktree_path"])
    assert _branch_exists(repo, rec["branch"])  # unmerged: -d refuses, work survives
    assert "kept" in out["note"]


def test_release_dirty_keeps_everything(repo, on):
    rec = wi.acquire("task-7", str(repo))
    out = wi.release("task-7", "dirty")
    assert out["cleanup_policy"] == "keep"
    assert os.path.isdir(rec["worktree_path"])
    assert _branch_exists(repo, rec["branch"])


def test_release_unknown_task_raises(on):
    with pytest.raises(wi.UnknownTaskError):
        wi.release("never-acquired", "clean")


def test_release_idempotent_and_conflict_on_different_outcome(repo, on):
    wi.acquire("task-7", str(repo))
    first = wi.release("task-7", "dirty")
    again = wi.release("task-7", "dirty")
    assert again["state"] == "released"
    with pytest.raises(wi.WorktreeConflictError):
        wi.release("task-7", "clean")
    assert first["outcome"] == "dirty"


def test_release_bad_outcome_raises(repo, on):
    wi.acquire("task-7", str(repo))
    with pytest.raises(ValueError):
        wi.release("task-7", "merged")


# --- crash reconciliation --------------------------------------------------------------------------


def test_reconcile_marks_vanished_tree_lost_then_reacquire_reuses_branch(repo, on):
    rec = wi.acquire("task-7", str(repo))
    shutil.rmtree(rec["worktree_path"])  # simulate a crash that lost the tree
    report = wi.reconcile()
    assert "task-7" in report["lost"]
    assert (wi.status("task-7") or {})["state"] == "orphan"
    again = wi.acquire("task-7", str(repo))  # same row, same branch, fresh checkout
    assert again["state"] == "acquired"
    assert again["worktree_path"] == rec["worktree_path"]
    assert os.path.isdir(again["worktree_path"])
    assert wi.reconcile() == {"stale": [], "lost": [], "untracked": []}


def test_reconcile_sweeps_dead_claimant_then_acquire_steals(repo, on):
    dead = _dead_pid()
    now = 1.0
    with wi._DB_LOCK, wi._transaction() as conn:
        conn.execute(
            """INSERT INTO worktree_ledger (task_id, repo_root, worktree_path, branch,
                   base_commit, state, owner_pid, owner_started_at, note,
                   created_at, updated_at)
               VALUES (?, ?, ?, ?, '', 'acquiring', ?, NULL, 'simulated crash mid-claim', ?, ?)""",
            (
                "ghost-1",
                str(repo),
                wi.worktree_path_for(str(repo), "ghost-1"),
                wi.branch_for("ghost-1"),
                dead,
                now,
                now,
            ),
        )
    report = wi.reconcile()
    assert "ghost-1" in report["stale"]
    assert (wi.status("ghost-1") or {})["state"] == "orphan"
    rec = wi.acquire("ghost-1", str(repo))  # dead owner: the row is stealable
    assert rec["state"] == "acquired"
    assert os.path.isdir(rec["worktree_path"])


def test_cross_process_crash_survives_and_reacquire_is_idempotent(
    repo, on, monkeypatch
):
    """A subprocess acquires and exits without releasing (crash): the tree survives, reconcile
    finds nothing wrong, and the parent process re-acquires the very same tree."""
    home = wi._db_path().parent
    env = {**os.environ, "HERMES_HOME": str(home), "PYTHONPATH": _tree_root()}
    code = (
        "from agent import worktree_isolation as wi;"
        f"r = wi.acquire('xproc-1', {str(repo)!r});print(r['worktree_path'])"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    child_path = proc.stdout.strip()
    assert os.path.isdir(child_path)
    assert wi.reconcile() == {"stale": [], "lost": [], "untracked": []}
    rec = wi.acquire("xproc-1", str(repo))
    assert rec["worktree_path"] == child_path  # same deterministic tree, no fork
    assert _worktree_count(repo) == 2


def test_reconcile_reports_untracked_trees_without_touching_them(repo, on):
    rogue = repo / ".worktrees" / "hasu-task-rogue-12345678"
    rogue.mkdir(parents=True)
    (rogue / "orphaned.txt").write_text("nobody booked me\n", encoding="utf-8")
    report = wi.reconcile(str(repo))
    assert str(rogue) in report["untracked"]
    assert (
        rogue.exists()
    )  # reported, never deleted — no affirmative proof of disposability


# --- misc ledger hygiene ------------------------------------------------------------------------------


def test_ledger_table_is_pure_additive(repo, on):
    import sqlite3

    wi.acquire("task-7", str(repo))
    conn = sqlite3.connect(wi._db_path())
    try:
        names = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert "worktree_ledger" in names
    finally:
        conn.close()


def test_list_records_filters_by_state(repo, on):
    wi.acquire("a-1", str(repo))
    wi.acquire("a-2", str(repo))
    wi.release("a-1", "clean")
    assert {r["task_id"] for r in wi.list_records("acquired")} == {"a-2"}
    assert {r["task_id"] for r in wi.list_records("released")} == {"a-1"}
    assert len(wi.list_records()) == 2


def _tree_root():
    return str(Path(__file__).resolve().parents[2])
