"""A5 retention pin: the hasu distribution ships session-history deletion pinned off.

Compaction archives instead of forgetting (the archived original is the evidence), so the
retention layer must not hard-DELETE ended sessions on an unattended timer: ``auto_prune``
stays False and ``retention_days`` is pinned to a century, keeping deletion an explicit,
human-invoked ``hermes sessions prune``. The A6 compatibility gate ships dark alongside.
"""
from hermes_cli.config_defaults import DEFAULT_CONFIG


def test_auto_prune_pinned_off():
    assert DEFAULT_CONFIG['sessions']['auto_prune'] is False


def test_retention_pinned_to_a_century():
    # 36500 days ≈ 100 years: an automatic sweep can never reach archived history.
    assert DEFAULT_CONFIG['sessions']['retention_days'] >= 36500


def test_resume_compat_gate_ships_dark():
    assert DEFAULT_CONFIG['sessions']['resume_compat_check'] is False


def _mk_ended_days_ago(db, sid, days):
    import time
    db.create_session(sid, source='cli')
    with db._lock:
        db._conn.execute(
            'UPDATE sessions SET ended_at=?, started_at=?, message_count=1 WHERE id=?',
            (time.time() - days * 86400, time.time() - days * 86400, sid))
        db._conn.commit()


def test_pinned_retention_spares_a_90_day_old_session(tmp_path):
    """Counterexample pair: the same 100-day-old ended session survives the pinned
    retention (36500) and would be deleted at the upstream 90 — the pin is behavior,
    not just a value."""
    from contextlib import closing
    from hermes_state import SessionDB

    with closing(SessionDB(tmp_path / 'state.db')) as db:
        _mk_ended_days_ago(db, 'old-chat', 100)
        result = db.maybe_auto_prune_and_vacuum(
            retention_days=DEFAULT_CONFIG['sessions']['retention_days'],
            min_interval_hours=0, vacuum=False)
        assert result['pruned'] == 0
        assert db.get_session('old-chat') is not None
        # The upstream default would have hard-deleted it — proving what the pin prevents.
        assert db.maybe_auto_prune_and_vacuum(
            retention_days=90, min_interval_hours=0, vacuum=False)['pruned'] == 1
        assert db.get_session('old-chat') is None
