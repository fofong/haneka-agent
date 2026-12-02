"""``GET /api/approvals/inbox`` — the read-only kernel approval inbox.

The queue is in-process state in ``tools.approval`` (``_gateway_queues``); the
endpoint reads it through ``snapshot_gateway_approvals``. The card contract:
an empty queue answers ``{total: 0, items: []}``; pending entries answer
replay-safe snapshots tagged with their session; the read never mutates the
queue (no resolve, no reorder, no pop).
"""

import types

import pytest
from starlette.testclient import TestClient

from hermes_cli import web_server


def _client(monkeypatch, hermes_home):
    hermes_home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    for key, value in (("auth_required", False), ("bound_host", None)):
        monkeypatch.setattr(web_server.app.state, key, value, raising=False)
    client = TestClient(web_server.app)
    client.headers[web_server._SESSION_HEADER_NAME] = web_server._SESSION_TOKEN
    return client


@pytest.fixture
def hermes_home(tmp_path, monkeypatch):
    home = tmp_path / "hermes"
    yield home
    monkeypatch.undo()


def _entry(**data):
    data.setdefault("request_id", "req-x")
    return types.SimpleNamespace(data=data, acknowledged=False, card_deny_only=True)


def test_empty_queue_answers_empty(monkeypatch, hermes_home):
    from tools import approval

    monkeypatch.setattr(approval, "_gateway_queues", {})
    client = _client(monkeypatch, hermes_home)
    resp = client.get("/api/approvals/inbox")
    assert resp.status_code == 200
    assert resp.json() == {"total": 0, "items": []}


def test_pending_entries_listed_per_session(monkeypatch, hermes_home):
    from tools import approval

    queues = {
        "sess-a": [
            _entry(command="rm -rf /tmp/x", description="clean tmp", pattern_key="rm"),
            _entry(
                command="curl http://x",
                description="fetch",
                pattern_key="curl",
                request_id="req-2",
            ),
        ],
        "sess-b": [
            _entry(command="sudo reboot", description="restart", pattern_key="sudo")
        ],
    }
    monkeypatch.setattr(approval, "_gateway_queues", queues)
    client = _client(monkeypatch, hermes_home)
    body = client.get("/api/approvals/inbox").json()

    assert body["total"] == 3
    assert len(body["items"]) == 3
    by_cmd = {item["command"]: item for item in body["items"]}
    assert by_cmd["rm -rf /tmp/x"]["session_key"] == "sess-a"
    assert by_cmd["rm -rf /tmp/x"]["description"] == "clean tmp"
    assert by_cmd["rm -rf /tmp/x"]["pattern_key"] == "rm"
    assert by_cmd["sudo reboot"]["session_key"] == "sess-b"
    assert by_cmd["curl http://x"]["request_id"] == "req-2"
    # display flags ride along; the queue itself is untouched
    assert all(item["card_deny_only"] is True for item in body["items"])
    assert all(item["acknowledged"] is False for item in body["items"])
    assert {k: len(v) for k, v in approval._gateway_queues.items()} == {
        "sess-a": 2,
        "sess-b": 1,
    }


def test_snapshot_is_a_copy_not_the_live_dict(monkeypatch, hermes_home):
    from tools import approval

    entry = _entry(command="ls", description="", pattern_key="ls")
    monkeypatch.setattr(approval, "_gateway_queues", {"s": [entry]})
    snapshot = approval.snapshot_gateway_approvals()
    snapshot[0]["command"] = "MUTATED"
    assert entry.data["command"] == "ls"
