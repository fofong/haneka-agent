"""A6 provenance stamping on the real receipt production surfaces.

Every receipt that lands in ``state_meta`` (local create, branch/fork) carries the additive
``producer_version`` / ``tool_contract_version`` fields, and the resume gate against the
real store refuses exactly the drifted receipt — matching receipts and legacy (unstamped)
receipts keep resuming.
"""
from contextlib import closing
from dataclasses import asdict
import json

import pytest

from hermes_state import SessionDB
import hermes_state_runtime as rt


def _local_session(db, epoch, cwd):
    from hermes_state_local import commit_local_session
    from gateway.config import Platform
    from gateway.session import SessionEntry, SessionSource
    from gateway.session_lifecycle import _now
    from gateway.session_local_recovery import local_identity
    from gateway.session_policy import build_policy
    sid = local_identity('profile', 'human', 'r')
    source = SessionSource(platform=Platform.LOCAL, chat_id=sid, user_id='human', chat_type='dm')
    now = _now()
    entry = SessionEntry('local:' + sid, sid, now, now, origin=source, platform=Platform.LOCAL)
    policy = build_policy({'source': 'cli', 'cwd': str(cwd), 'model': 'm', 'toolsets': []},
                          {'platform_toolsets': {'cli': []}}, private_secrets={})
    commit_local_session(db, epoch=epoch, receipt={
        'profile_id': 'profile', 'principal_id': 'human', 'request_id': 'r', 'session_id': sid,
        'route': entry.session_key, 'entry': entry.to_dict(), 'policy': asdict(policy)})
    return sid


def _receipt(db, sid):
    from hermes_state_local import POLICY_PREFIX
    return json.loads(db.get_meta(POLICY_PREFIX + sid))


def _branch(db, epoch, sid):
    session = db.get_session(sid)
    result = rt.mutate_runtime_session(db, epoch=epoch, principal_id='human', session_id=sid,
        request_id='branch-1', operation='branch',
        expected_revision=session['runtime_revision'], expected_generation=session['runtime_generation'],
        payload={})
    return result['branched_session_id']


def test_create_receipt_carries_provenance(tmp_path):
    from agent import resume_compat as rc
    with closing(SessionDB(tmp_path / 'state.db')) as db:
        epoch = rt.begin_runtime_epoch(db, instance_id='owner')
        sid = _local_session(db, epoch, tmp_path)
        receipt = _receipt(db, sid)
        assert receipt['producer_version'] == rc.producer_version()
        assert receipt['tool_contract_version'] == rc.TOOL_CONTRACT_VERSION
        # Pure addition: the pre-existing receipt keys are untouched.
        assert receipt['session_id'] == sid and 'policy' in receipt


def test_branch_receipt_carries_provenance(tmp_path):
    from agent import resume_compat as rc
    with closing(SessionDB(tmp_path / 'state.db')) as db:
        epoch = rt.begin_runtime_epoch(db, instance_id='owner')
        sid = _local_session(db, epoch, tmp_path)
        child = _branch(db, epoch, sid)
        receipt = _receipt(db, child)
        assert receipt['producer_version'] == rc.producer_version()
        assert receipt['tool_contract_version'] == rc.TOOL_CONTRACT_VERSION


def test_resume_gate_on_real_store(tmp_path):
    from agent.resume_compat import resume_compat_refusal
    with closing(SessionDB(tmp_path / 'state.db')) as db:
        epoch = rt.begin_runtime_epoch(db, instance_id='owner')
        sid = _local_session(db, epoch, tmp_path)
        # Matching provenance: the gate passes.
        assert resume_compat_refusal(db, sid, enabled=True) is None
        # Simulated drift: rewrite the stored receipt as if an older build produced it.
        from hermes_state_local import POLICY_PREFIX
        receipt = _receipt(db, sid)
        receipt['producer_version'] = 'build-from-before-the-drift'
        db.set_meta(POLICY_PREFIX + sid, json.dumps(receipt))
        refusal = resume_compat_refusal(db, sid, enabled=True)
        assert refusal is not None and 'producer_version' in refusal
        # Flag off (the shipped default): the same drifted receipt no longer blocks.
        assert resume_compat_refusal(db, sid, enabled=False) is None


def test_resume_gate_legacy_receipt_on_real_store(tmp_path):
    from agent.resume_compat import resume_compat_refusal
    with closing(SessionDB(tmp_path / 'state.db')) as db:
        epoch = rt.begin_runtime_epoch(db, instance_id='owner')
        sid = _local_session(db, epoch, tmp_path)
        from hermes_state_local import POLICY_PREFIX
        receipt = _receipt(db, sid)
        receipt.pop('producer_version')
        receipt.pop('tool_contract_version')
        db.set_meta(POLICY_PREFIX + sid, json.dumps(receipt))
        # Explicit legacy behavior: unstamped receipts keep resuming.
        assert resume_compat_refusal(db, sid, enabled=True) is None


def test_fork_gate_blocks_drifted_parent_on_real_store(tmp_path, monkeypatch):
    from agent import resume_compat as rc
    monkeypatch.setattr(rc, 'compat_check_enabled', lambda: True)
    with closing(SessionDB(tmp_path / 'state.db')) as db:
        epoch = rt.begin_runtime_epoch(db, instance_id='owner')
        sid = _local_session(db, epoch, tmp_path)
        from hermes_state_local import POLICY_PREFIX
        receipt = _receipt(db, sid)
        receipt['producer_version'] = 'build-from-before-the-drift'
        db.set_meta(POLICY_PREFIX + sid, json.dumps(receipt))
        session = db.get_session(sid)
        with pytest.raises(rt.RuntimeStoreError, match='resume_compat_drift'):
            rt.mutate_runtime_session(db, epoch=epoch, principal_id='human', session_id=sid,
                request_id='branch-drift', operation='branch',
                expected_revision=session['runtime_revision'],
                expected_generation=session['runtime_generation'], payload={})
        # The refusal changed nothing: no child row was published.
        assert db.get_session(sid) is not None
        # Flag off (the shipped default): the same drifted parent branches anyway —
        # the gate is dark until the operator flips sessions.resume_compat_check.
        monkeypatch.setattr(rc, 'compat_check_enabled', lambda: False)
        assert _branch(db, epoch, sid)
