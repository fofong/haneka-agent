"""A6 resume-point compatibility: drifted provenance refuses to continue (agent/resume_compat).

The refusal direction is the contract: a receipt whose stamped build / tool contract /
plan-hash disagrees with this process must REFUSE the continuation (escalate to a human),
never silently repair. Elements one side cannot name assert nothing — that is the explicit
legacy-receipt behavior, pinned here.
"""
import json

import pytest

from agent import resume_compat as rc
from hermes_state_runtime import RuntimeStoreError


class _FakeDB:
    """Minimal store surface the gate uses (``get_meta`` on the receipt key)."""

    def __init__(self, receipt):
        self._receipt = receipt

    def get_meta(self, key):
        from hermes_state_local import POLICY_PREFIX
        if key != POLICY_PREFIX + self.sid:
            return None
        return json.dumps(self._receipt) if self._receipt is not None else None


def _db(receipt, sid='sess-1'):
    db = _FakeDB(receipt)
    db.sid = sid
    return db


# --------------------------------------------------------------------------- checker

def test_matching_receipt_passes():
    receipt = {'producer_version': 'v1.2.3', 'tool_contract_version': rc.TOOL_CONTRACT_VERSION}
    assert rc.check_receipt_compat(receipt, producer='v1.2.3') == []


def test_producer_version_drift_refuses():
    receipt = {'producer_version': 'v1.2.3'}
    reasons = rc.check_receipt_compat(receipt, producer='v9.9.9')
    assert any(r.startswith('producer_version:') for r in reasons)


def test_tool_contract_drift_refuses():
    receipt = {'tool_contract_version': '0'}
    reasons = rc.check_receipt_compat(receipt, tool_contract='1')
    assert any(r.startswith('tool_contract_version:') for r in reasons)


def test_plan_hash_drift_refuses():
    receipt = {'plan_hash': rc.compute_plan_hash({'steps': ['a']})}
    reasons = rc.check_receipt_compat(receipt, plan_hash=rc.compute_plan_hash({'steps': ['b']}))
    assert any(r.startswith('plan_hash:') for r in reasons)


def test_plan_hash_match_passes():
    plan = {'steps': ['a', 'b']}
    receipt = {'plan_hash': rc.compute_plan_hash(plan)}
    assert rc.check_receipt_compat(receipt, plan_hash=rc.compute_plan_hash(plan)) == []


def test_legacy_receipt_without_fields_passes():
    # Explicit contract: a receipt predating provenance stamping is compatible, not refused.
    assert rc.check_receipt_compat({'session_id': 'x', 'policy': {}}) == []


def test_unknown_current_version_asserts_nothing():
    assert rc.check_receipt_compat({'producer_version': 'v1'}, producer='unknown') == []


def test_unknown_receipt_version_asserts_nothing():
    assert rc.check_receipt_compat({'producer_version': 'unknown'}, producer='v1') == []


def test_plan_element_skipped_without_caller_plan():
    # The receipt carries a plan hash but the resumer (plain CLI /resume) has no plan:
    # the element is unasserted on the current side and must not refuse.
    assert rc.check_receipt_compat({'plan_hash': 'sha256:abc'}) == []


def test_non_dict_receipt_passes():
    assert rc.check_receipt_compat(None) == []
    assert rc.check_receipt_compat('not-a-receipt') == []


# ----------------------------------------------------------------------- plan hashing

def test_compute_plan_hash_stable_across_key_order():
    assert rc.compute_plan_hash({'a': 1, 'b': 2}) == rc.compute_plan_hash({'b': 2, 'a': 1})


def test_compute_plan_hash_distinguishes_content():
    assert rc.compute_plan_hash({'a': 1}) != rc.compute_plan_hash({'a': 2})


def test_compute_plan_hash_accepts_plain_string():
    assert rc.compute_plan_hash('plan-text').startswith('sha256:')


# ------------------------------------------------------------------- stamp_provenance

def test_stamp_provenance_is_additive_and_idempotent():
    receipt = {'session_id': 'x', 'tool_contract_version': 'keep-me'}
    rc.stamp_provenance(receipt)
    rc.stamp_provenance(receipt)
    assert receipt['tool_contract_version'] == 'keep-me'  # existing values are never moved
    assert 'producer_version' in receipt
    assert 'session_id' in receipt  # nothing removed


# ------------------------------------------------------------------------- entry gate

def test_gate_flag_off_never_reads(monkeypatch):
    # enabled=False (the shipped default path): even a drifted receipt passes untouched.
    db = _db({'producer_version': 'from-a-previous-century'})
    assert rc.resume_compat_refusal(db, 'sess-1', enabled=False) is None


def test_gate_drift_refuses():
    db = _db({'producer_version': 'from-a-previous-century'})
    refusal = rc.resume_compat_refusal(db, 'sess-1', enabled=True)
    assert refusal is not None and rc.REFUSAL_REASON in refusal


def test_gate_matching_passes():
    db = _db({'producer_version': rc.producer_version(),
              'tool_contract_version': rc.TOOL_CONTRACT_VERSION})
    assert rc.resume_compat_refusal(db, 'sess-1', enabled=True) is None


def test_gate_legacy_receipt_passes():
    assert rc.resume_compat_refusal(_db({'session_id': 'sess-1'}), 'sess-1', enabled=True) is None


def test_gate_no_receipt_passes():
    # A plain CLI session has no local receipt: nothing to verify, never blocked.
    assert rc.resume_compat_refusal(_db(None), 'sess-1', enabled=True) is None


def test_gate_unreadable_receipt_fails_open():
    class _Junk:
        def get_meta(self, key):
            return '{not json'
    assert rc.resume_compat_refusal(_Junk(), 'sess-1', enabled=True) is None


def test_gate_probe_error_fails_open():
    class _Broken:
        def get_meta(self, key):
            raise RuntimeError('store offline')
    assert rc.resume_compat_refusal(_Broken(), 'sess-1', enabled=True) is None


def test_gate_db_without_get_meta_passes():
    assert rc.resume_compat_refusal(object(), 'sess-1', enabled=True) is None


def test_gate_empty_session_id_passes():
    assert rc.resume_compat_refusal(_db({'producer_version': 'x'}), '', enabled=True) is None


def test_flag_reads_config_default_off(monkeypatch):
    import hermes_cli.config as cfg

    monkeypatch.setattr(cfg, 'load_config_readonly', dict)
    assert rc.compat_check_enabled() is False
    monkeypatch.setattr(cfg, 'load_config_readonly', lambda: dict(sessions=dict(resume_compat_check=True)))
    assert rc.compat_check_enabled() is True


# --------------------------------------------------------------------- evidence chain

def test_refusal_event_written_to_evidence(tmp_path, monkeypatch):
    import hermes_constants

    monkeypatch.setattr(hermes_constants, 'get_default_hermes_root', lambda **kw: tmp_path)
    rc.record_refusal('sess-9', ['producer_version: receipt=old current=new'], extra={'via': 'fork'})
    line = (tmp_path / 'resume_compat_refusals.jsonl').read_text(encoding='utf-8').strip()
    record = json.loads(line)
    assert record['event'] == rc.REFUSAL_REASON
    assert record['session_id'] == 'sess-9'
    assert record['via'] == 'fork'


def test_refusal_event_never_raises(tmp_path, monkeypatch):
    import hermes_constants

    def _boom(**kw):
        raise RuntimeError('no home')
    monkeypatch.setattr(hermes_constants, 'get_default_hermes_root', _boom)
    rc.record_refusal('sess-9', ['x'])  # must not raise


def test_gate_refusal_records_evidence(tmp_path, monkeypatch):
    import hermes_constants

    monkeypatch.setattr(hermes_constants, 'get_default_hermes_root', lambda **kw: tmp_path)
    db = _db({'producer_version': 'old-build'}, sid='sess-ev')
    assert rc.resume_compat_refusal(db, 'sess-ev', enabled=True) is not None
    assert (tmp_path / 'resume_compat_refusals.jsonl').exists()


# -------------------------------------------------------------------------- fork gate

def test_fork_gate_drift_raises_structured_refusal():
    with pytest.raises(RuntimeStoreError) as exc:
        rc.fork_compat_check({'session_id': 'p', 'producer_version': 'old-build'}, enabled=True)
    assert exc.value.reason == rc.REFUSAL_REASON


def test_fork_gate_matching_passes():
    rc.fork_compat_check({'session_id': 'p', 'producer_version': rc.producer_version()}, enabled=True)


def test_fork_gate_flag_off_is_noop():
    rc.fork_compat_check({'session_id': 'p', 'producer_version': 'old-build'}, enabled=False)
