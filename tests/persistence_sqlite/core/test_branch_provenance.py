"""Tests for fork-branch provenance + dependency contamination (A3,
hermes_state_branch_provenance.py).

Recording the five provenance fields, transitive contamination along
``dependency_ids`` (chain / diamond / cycle / self-loop), idempotent re-mark and
re-record (contamination is never laundered), the correction plan/surface, the
flag-gated fork-receipt stamp, and the mandated counter-example: with the gate off
the fork hook must leave the receipt byte-identical — the fixtures have detection
power. Fully offline and deterministic.
"""

import json
import sqlite3

import pytest

import hermes_state_branch_provenance as bp


@pytest.fixture(autouse=True)
def _fresh_db(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setattr(bp, "_db_path", lambda: home / "state.db")
    monkeypatch.delenv("HERMES_BRANCH_PROVENANCE", raising=False)
    yield


def _on(monkeypatch):
    monkeypatch.setenv("HERMES_BRANCH_PROVENANCE", "1")


def _off(monkeypatch):
    monkeypatch.setenv("HERMES_BRANCH_PROVENANCE", "0")


# --- gate --------------------------------------------------------------------------------------------


def test_default_off():
    assert bp.branch_provenance_enabled() is False
    assert bp.branch_provenance_enabled(config={}) is False
    assert (
        bp.branch_provenance_enabled(config={"database": {"branch_provenance": True}})
        is True
    )


# --- record ------------------------------------------------------------------------------------------


def test_record_roundtrip_with_five_fields():
    bp.record_provenance(
        "t1",
        input_hash="in-1",
        output_hash="out-1",
        dependency_ids=["a", "b", "a"],
        effect_refs=["eff-9"],
    )
    row = bp.get_provenance("t1")
    assert row["input_hash"] == "in-1" and row["output_hash"] == "out-1"
    assert row["dependency_ids"] == [
        "a",
        "b",
    ]  # dedup + sort keeps replays byte-identical
    assert row["effect_refs"] == ["eff-9"]
    assert row["status"] == "clean"
    assert row["recorded_at"] <= row["updated_at"]


def test_get_provenance_unknown_is_none():
    assert bp.get_provenance("nope") is None


def test_re_record_idempotent_and_amend_preserves_status():
    bp.record_provenance("t1", input_hash="in-1", dependency_ids=["a"])
    first = bp.get_provenance("t1")
    bp.record_provenance("t1", input_hash="in-1", dependency_ids=["a"])  # exact replay
    again = bp.get_provenance("t1")
    assert len(bp.list_provenance()) == 1
    assert again["recorded_at"] == first["recorded_at"]
    # amend only the output; None fields must not blank stored ones
    bp.record_provenance("t1", output_hash="out-2")
    amended = bp.get_provenance("t1")
    assert amended["input_hash"] == "in-1" and amended["dependency_ids"] == ["a"]
    assert amended["output_hash"] == "out-2"


def test_re_record_does_not_launder_contamination():
    bp.record_provenance("t1", output_hash="bad")
    bp.mark_contaminated("t1", reason="bad output")
    bp.record_provenance("t1", output_hash="re-booked")
    assert bp.is_contaminated("t1")  # only mark_corrected may clear status


# --- contamination propagation -----------------------------------------------------------------------


def test_chain_propagates_transitively():
    # C depends on B, B depends on A: contaminating A must reach C.
    bp.record_provenance("A", output_hash="a")
    bp.record_provenance("B", dependency_ids=["A"])
    bp.record_provenance("C", dependency_ids=["B"])
    result = bp.mark_contaminated("A", reason="poison")
    assert result["newly_contaminated"] == ["A", "B", "C"]
    assert result["already_contaminated"] == []
    assert bp.is_contaminated("C")
    for row in bp.list_contaminated():
        assert (
            row["contamination_root"] == "A" and row["contamination_reason"] == "poison"
        )


def test_diamond_marks_each_node_once():
    # D depends on B and C; both depend on A (diamond).
    bp.record_provenance("A")
    bp.record_provenance("B", dependency_ids=["A"])
    bp.record_provenance("C", dependency_ids=["A"])
    bp.record_provenance("D", dependency_ids=["B", "C"])
    result = bp.mark_contaminated("A")
    assert sorted(result["newly_contaminated"]) == ["A", "B", "C", "D"]
    assert (
        len(result["newly_contaminated"]) == 4
    )  # D reached via two paths, marked once


def test_cycle_terminates_and_marks_both():
    bp.record_provenance("X", dependency_ids=["Y"])
    bp.record_provenance("Y", dependency_ids=["X"])
    result = bp.mark_contaminated("X")  # would loop forever without the visited set
    assert sorted(result["newly_contaminated"]) == ["X", "Y"]


def test_self_loop_terminates():
    bp.record_provenance("S", dependency_ids=["S"])
    result = bp.mark_contaminated("S")
    assert result["newly_contaminated"] == ["S"]


def test_contamination_flows_downstream_only():
    bp.record_provenance("A")
    bp.record_provenance("B", dependency_ids=["A"])
    bp.mark_contaminated("B")
    assert bp.is_contaminated("B")
    assert not bp.is_contaminated("A")  # upstream stays clean


def test_unrelated_tasks_untouched():
    bp.record_provenance("A")
    bp.record_provenance("Z", dependency_ids=["other"])
    bp.mark_contaminated("A")
    assert not bp.is_contaminated("Z")


def test_remark_is_idempotent_and_keeps_first_root():
    bp.record_provenance("A")
    bp.record_provenance("B", dependency_ids=["A"])
    first = bp.mark_contaminated("A", reason="first")
    assert sorted(first["newly_contaminated"]) == ["A", "B"]
    second = bp.mark_contaminated("A", reason="second")
    assert second["newly_contaminated"] == []
    assert sorted(second["already_contaminated"]) == ["A", "B"]
    assert (
        bp.get_provenance("B")["contamination_reason"] == "first"
    )  # original stamp survives


def test_mark_contaminated_autoboooks_unknown_seed():
    result = bp.mark_contaminated("ghost", reason="judged invalid")
    assert result["newly_contaminated"] == ["ghost"]
    assert bp.get_provenance("ghost")["status"] == "contaminated"


# --- graph queries ------------------------------------------------------------------------------------


def test_dependents_and_closure():
    bp.record_provenance("A")
    bp.record_provenance("B", dependency_ids=["A"])
    bp.record_provenance("C", dependency_ids=["B"])
    assert bp.dependents_of("A") == ["B"]
    assert bp.downstream_closure("A") == ["B", "C"]
    assert bp.downstream_closure("C") == []


# --- correction surface --------------------------------------------------------------------------------


def test_correction_plan_lists_seed_and_closure_with_effect_refs():
    bp.record_provenance("A", output_hash="bad", effect_refs=["eff-1", "eff-2"])
    bp.record_provenance("B", dependency_ids=["A"], effect_refs=["eff-3"])
    bp.record_provenance("C", dependency_ids=["B"])
    bp.record_provenance("UNRELATED")
    bp.mark_contaminated("A", reason="bad output")
    plan = bp.correction_plan("A")
    assert plan["seed"] == "A"
    assert [t["task_id"] for t in plan["tasks"]] == ["A", "B", "C"]
    assert plan["tasks"][0]["effect_refs"] == ["eff-1", "eff-2"]
    assert all(t["status"] == "contaminated" for t in plan["tasks"])
    assert all(t["task_id"] != "UNRELATED" for t in plan["tasks"])


def test_mark_corrected_clears_only_the_task_re_run():
    bp.record_provenance("A")
    bp.record_provenance("B", dependency_ids=["A"])
    bp.mark_contaminated("A")
    assert bp.mark_corrected("A", output_hash="fixed") == ["A"]
    assert not bp.is_contaminated("A")
    assert bp.get_provenance("A")["output_hash"] == "fixed"
    root_row = bp.get_provenance("A")
    assert root_row["contamination_root"] is None
    assert bp.is_contaminated("B")  # downstream stays until IT is re-run
    assert bp.mark_corrected("A") == []  # second call is a no-op
    assert bp.mark_corrected("B") == ["B"]
    assert not bp.is_contaminated("B")


# --- fork hook (branch receipt stamping) ---------------------------------------------------------------


def _mem_conn():
    return sqlite3.connect(":memory:")


def test_fork_input_hash_deterministic():
    a = bp.fork_input_hash("p", "c", [1, 2, 3])
    assert a == bp.fork_input_hash("p", "c", [1, 2, 3])
    assert a != bp.fork_input_hash("p", "c", [1, 2])
    assert a.startswith("sha256:")


def test_fork_stamp_gate_off_is_byte_identical(monkeypatch):
    _off(monkeypatch)
    receipt = {"session_id": "child-1", "policy": {"keep": 1}}
    before = json.dumps(receipt, sort_keys=True)
    conn = _mem_conn()
    out = bp.stamp_fork_provenance(conn, receipt, parent_id="parent-1")
    assert (
        json.dumps(out, sort_keys=True) == before
    )  # counter-example: no A3 fields at all
    tables = conn.execute(
        "SELECT name FROM sqlite_master WHERE name='branch_provenance'"
    ).fetchone()
    assert tables is None  # not even the table is created


def test_fork_stamp_adds_five_fields_and_books_row(monkeypatch):
    _on(monkeypatch)
    conn = _mem_conn()
    receipt = {"session_id": "child-1"}
    out = bp.stamp_fork_provenance(
        conn,
        receipt,
        parent_id="parent-1",
        ancestors=["root", "parent-1"],
        copied_row_ids=[10, 11],
    )
    assert out["dependency_ids"] == ["root", "parent-1"]
    assert out["input_hash"].startswith("sha256:")
    assert out["output_hash"] == "" and out["effect_refs"] == []
    row = conn.execute(
        "SELECT * FROM branch_provenance WHERE task_id='child-1'"
    ).fetchone()
    assert row is not None
    assert json.loads(row[3]) == ["parent-1", "root"]


def test_fork_stamp_idempotent_and_respects_existing_values(monkeypatch):
    _on(monkeypatch)
    conn = _mem_conn()
    receipt = {"session_id": "child-1", "input_hash": "caller-set"}
    bp.stamp_fork_provenance(conn, receipt, parent_id="p")
    bp.stamp_fork_provenance(conn, receipt, parent_id="p")  # replay
    rows = conn.execute("SELECT COUNT(*) FROM branch_provenance").fetchone()[0]
    assert rows == 1  # INSERT OR IGNORE: first booking wins
    assert receipt["input_hash"] == "caller-set"  # setdefault never overwrites


def test_fork_stamp_contaminates_branches_via_lineage(monkeypatch):
    _on(monkeypatch)
    # grandparent -> parent -> child fork chain, booked on the module's own store
    bp.record_provenance("grandparent")
    with bp._transaction() as conn:  # fork transaction's conn == mark reads same store
        bp.stamp_fork_provenance(
            conn, {"session_id": "parent"}, parent_id="grandparent"
        )
        bp.stamp_fork_provenance(
            conn,
            {"session_id": "child"},
            parent_id="parent",
            ancestors=["grandparent", "parent"],
        )
    result = bp.mark_contaminated("grandparent", reason="bad fork source")
    assert sorted(result["newly_contaminated"]) == ["child", "grandparent", "parent"]
