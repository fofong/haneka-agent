"""cron/missed_runs.py books every ``missed`` ledger row with a resume_hint (D2b integration)."""

from __future__ import annotations

import pytest

from cron import missed_runs


@pytest.fixture
def captured_details(monkeypatch):
    """Swallow the ledger write; collect the ``detail`` each _book_missed call would record."""
    details: list[str] = []

    def fake_record(job_id, *, count, first_instant, detail):
        details.append(detail)

    monkeypatch.setattr("cron.executions.record_missed_occurrences", fake_record)
    return details


def test_missed_row_carries_resume_hint(captured_details):
    missed_runs._book_missed(
        {"id": "job-1"}, 3, "2026-11-15T00:00:00", "skipped, catch-up off", capped=False
    )
    assert len(captured_details) == 1
    detail = captured_details[0]
    assert detail.startswith("skipped, catch-up off; ")
    assert "resume_hint kind=" in detail
    assert "backoff=60/240/960" in detail
    assert "attempts=3" in detail


def test_hint_classifies_timeout_shaped_miss(captured_details):
    missed_runs._book_missed(
        {"id": "job-2"}, 1, None, "gateway timed out during outage", capped=False
    )
    assert "kind=transient resumable=true" in captured_details[0]


def test_capped_detail_keeps_both_suffixes(captured_details):
    missed_runs._book_missed({"id": "job-3"}, 1000, None, "skipped", capped=True)
    detail = captured_details[0]
    assert "counting stopped at 1000" in detail
    assert "resume_hint " in detail


def test_classification_failure_never_blocks_booking(captured_details, monkeypatch):
    def boom(_):
        raise RuntimeError("classifier exploded")

    monkeypatch.setattr(missed_runs, "classify_failure", boom, raising=False)
    monkeypatch.setattr("cron.resume_policy.classify_failure", boom)
    missed_runs._book_missed({"id": "job-4"}, 1, None, "plain miss", capped=False)
    # Hint step swallowed; the row is still booked with the original detail.
    assert captured_details == ["plain miss"]
