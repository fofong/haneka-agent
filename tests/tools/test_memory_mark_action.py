"""Regression for PLAN-COGNITIVE-OPT-V1 P0-1 (HAI-Bench v0.3 DEF-1): stale memory read as
authoritative misled the agent twice, and the tool offered only add/patch/remove — an entry
known to be outdated could be silently deleted (losing the correction trail) but never
flagged. The ``mark`` action prefixes an entry with its epistemic state
(STALE/CONFLICTED/FALSIFIED/SUPERSEDED; VERIFIED clears), and the rendered block gains a
legend so the prefixes are read as state, not as part of the fact."""

import json

import pytest

from tools.memory_tool import destructive_ops, memory_tool
from tools.memory_tool_store import MemoryStore

FACT = "VPS fleet lives on 203.0.113.10"


@pytest.fixture
def marked_store(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / ".hermes"))
    s = MemoryStore(memory_char_limit=500, user_char_limit=300)
    s.add("memory", FACT)
    return s


class TestMarkSingleOp:
    def test_mark_prefixes_entry_and_reports_before_after(self, marked_store):
        result = json.loads(memory_tool(action="mark", old_text="VPS fleet", content="STALE",
                                        store=marked_store))
        assert result["success"] is True
        assert marked_store._entries_for("memory") == [f"[STALE] {FACT}"]
        assert result["marked_entry_before"] == FACT
        assert result["marked_entry_after"] == f"[STALE] {FACT}"

    def test_remark_replaces_state_without_stacking(self, marked_store):
        memory_tool(action="mark", old_text="VPS fleet", content="STALE", store=marked_store)
        result = json.loads(memory_tool(action="mark", old_text="VPS fleet", content="SUPERSEDED",
                                        store=marked_store))
        assert result["success"] is True
        assert marked_store._entries_for("memory") == [f"[SUPERSEDED] {FACT}"]

    def test_verified_clears_the_prefix(self, marked_store):
        memory_tool(action="mark", old_text="VPS fleet", content="FALSIFIED", store=marked_store)
        result = json.loads(memory_tool(action="mark", old_text="VPS fleet", content="VERIFIED",
                                        store=marked_store))
        assert result["success"] is True
        assert marked_store._entries_for("memory") == [FACT]

    def test_mark_same_state_is_idempotent(self, marked_store):
        memory_tool(action="mark", old_text="VPS fleet", content="STALE", store=marked_store)
        result = json.loads(memory_tool(action="mark", old_text="VPS fleet", content="stale",
                                        store=marked_store))
        assert result["success"] is True
        assert "already marked" in result["message"]
        assert marked_store._entries_for("memory") == [f"[STALE] {FACT}"]

    def test_unknown_state_rejected_without_write(self, marked_store):
        result = json.loads(memory_tool(action="mark", old_text="VPS fleet", content="EXPIRED",
                                        store=marked_store))
        assert result["success"] is False
        assert "Unknown state" in result["error"]
        assert marked_store._entries_for("memory") == [FACT]

    def test_mark_requires_old_text(self, marked_store):
        result = json.loads(memory_tool(action="mark", content="STALE", store=marked_store))
        assert result["success"] is False
        assert "old_text" in result["error"]

    def test_mark_requires_state_content(self, marked_store):
        result = json.loads(memory_tool(action="mark", old_text="VPS fleet", store=marked_store))
        assert result["success"] is False
        assert "STALE" in result["error"]

    def test_mark_unmatched_old_text_fails_without_write(self, marked_store):
        result = json.loads(memory_tool(action="mark", old_text="no such entry", content="STALE",
                                        store=marked_store))
        assert result["success"] is False
        assert marked_store._entries_for("memory") == [FACT]


class TestMarkBatch:
    def test_batch_mark_and_add_apply_together(self, marked_store):
        result = json.loads(memory_tool(target="memory", store=marked_store, operations=[
            {"action": "mark", "old_text": "VPS fleet", "content": "STALE"},
            {"action": "add", "content": "VPS fleet moved to 198.12.116.173"},
        ]))
        assert result["success"] is True
        assert marked_store._entries_for("memory") == [
            f"[STALE] {FACT}", "VPS fleet moved to 198.12.116.173"]

    def test_batch_bad_state_aborts_whole_batch(self, marked_store):
        result = json.loads(memory_tool(target="memory", store=marked_store, operations=[
            {"action": "add", "content": "should not land"},
            {"action": "mark", "old_text": "VPS fleet", "content": "NOPE"},
        ]))
        assert result["success"] is False
        assert marked_store._entries_for("memory") == [FACT]

    def test_batch_mark_pinned_entry_replays_exactly(self, marked_store):
        # Staged-replay shape: the op carries the full entry the approver reviewed.
        result = json.loads(memory_tool(target="memory", store=marked_store, operations=[
            {"action": "mark", "old_text": "VPS fleet", "content": "STALE", "matched_entry": FACT},
        ]))
        assert result["success"] is True
        assert marked_store._entries_for("memory") == [f"[STALE] {FACT}"]

    def test_batch_mark_stale_pin_is_refused(self, marked_store):
        result = json.loads(memory_tool(target="memory", store=marked_store, operations=[
            {"action": "mark", "old_text": "VPS fleet", "content": "STALE",
             "matched_entry": "an entry the approver saw"},
        ]))
        assert result["success"] is False
        assert marked_store._entries_for("memory") == [FACT]


class TestMarkSemantics:
    def test_mark_is_not_destructive_for_background_review(self):
        # Background review may flag staleness unattended; only deletes stay gated.
        assert destructive_ops({"action": "mark", "target": "memory",
                                "content": "STALE", "old_text": "x"}) == []
        assert destructive_ops({"action": "batch", "target": "memory", "operations": [
            {"action": "mark", "old_text": "x", "content": "STALE"}]}) == []

    def test_render_block_gains_legend_only_when_marked(self, marked_store):
        assert "[EPISTEMIC STATES]" not in marked_store._render_block("memory", [FACT])
        block = marked_store._render_block("memory", [f"[STALE] {FACT}"])
        assert "[EPISTEMIC STATES]" in block
        assert f"[STALE] {FACT}" in block

    def test_schema_offers_mark(self):
        from tools.memory_tool import MEMORY_SCHEMA
        actions = MEMORY_SCHEMA["parameters"]["properties"]["operations"]["items"]["properties"][
            "action"]["enum"]
        assert "mark" in actions
