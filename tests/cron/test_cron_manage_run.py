"""cron.manage ``run`` action — fire-now passthrough.

The floating task board (desktop) fires jobs through this action. The handler
must forward ``action='run'`` with the job id to ``cronjob()`` (which claims
at-most-once and fires in the background) and pass the fire handle through.
"""

import json


def test_cron_manage_run_forwards_job_id_to_cronjob(monkeypatch):
    calls = []

    def fake_cronjob(**kwargs):
        calls.append(kwargs)
        return json.dumps({"success": True, "job_id": kwargs.get("job_id"), "fired": True})

    monkeypatch.setattr("tools.cronjob_tools.cronjob", fake_cronjob)

    from tui_gateway import server

    resp = server.handle_request(
        {
            "id": "1",
            "method": "cron.manage",
            "params": {"action": "run", "name": "job-run-1"},
        }
    )

    assert "result" in resp, resp
    assert calls == [{"action": "run", "job_id": "job-run-1"}]
    assert resp["result"]["success"] is True
    assert resp["result"]["job_id"] == "job-run-1"


def test_cron_manage_run_missing_name_reports_tool_error(monkeypatch):
    # No `name` → cronjob() itself rejects jobless run; the handler must not
    # invent a job id. The tool's error JSON passes through untouched.
    def fake_cronjob(**kwargs):
        return json.dumps({"success": False, "error": "job_id is required for action 'run'"})

    monkeypatch.setattr("tools.cronjob_tools.cronjob", fake_cronjob)

    from tui_gateway import server

    resp = server.handle_request({"id": "2", "method": "cron.manage", "params": {"action": "run"}})

    assert "result" in resp, resp
    assert resp["result"]["success"] is False
