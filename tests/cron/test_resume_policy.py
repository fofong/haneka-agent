"""cron/resume_policy.py — failure-signature classification for resume decisions (D2b)."""

from __future__ import annotations

from cron.resume_policy import (
    BACKOFF_S,
    MAX_ATTEMPTS,
    classify_failure,
    format_resume_hint,
)


def _assert_ladder(result):
    assert result["backoff_s"] == list(BACKOFF_S) == [60, 240, 960]
    assert result["max_attempts"] == MAX_ATTEMPTS == 3


class TestClassifyFailure:
    def test_transient_timeout(self):
        r = classify_failure("Request timed out after 300s")
        assert r["kind"] == "transient" and r["resumable"] is True
        _assert_ladder(r)

    def test_transient_connection_reset(self):
        r = classify_failure("ConnectionResetError: connection reset by peer")
        assert r["kind"] == "transient" and r["resumable"] is True

    def test_auth_not_resumable(self):
        r = classify_failure("Error code: 401 - invalid api key provided")
        assert r["kind"] == "auth" and r["resumable"] is False

    def test_rate_limit_resumable(self):
        r = classify_failure("Error code: 429 - too many requests")
        assert r["kind"] == "rate_limit" and r["resumable"] is True

    def test_config_not_resumable(self):
        r = classify_failure("invalid model 'gpt-nope' in job config")
        assert r["kind"] == "config" and r["resumable"] is False

    def test_context_overflow_not_resumable(self):
        r = classify_failure("context_length_exceeded: maximum context window exceeded")
        assert r["kind"] == "context_overflow" and r["resumable"] is False

    def test_model_unavailable_resumable(self):
        r = classify_failure("503 Service Unavailable: model is overloaded")
        assert r["kind"] == "model_unavailable" and r["resumable"] is True

    def test_unknown_is_resumable(self):
        r = classify_failure("something nobody has ever seen")
        assert r["kind"] == "unknown" and r["resumable"] is True

    def test_empty_and_none_error_is_unknown(self):
        assert classify_failure("")["kind"] == "unknown"
        assert classify_failure(None)["kind"] == "unknown"

    def test_priority_rate_limit_beats_transient(self):
        # A 429 body that also mentions a connection hiccup is still a rate limit.
        r = classify_failure("429 too many requests (connection was fine)")
        assert r["kind"] == "rate_limit"

    def test_http_code_needs_word_boundary(self):
        # "14290" tokens must not classify as a 429 rate limit.
        r = classify_failure("prompt used 14290 tokens")
        assert r["kind"] != "rate_limit"

    def test_exit_reason_outranks_text(self):
        r = classify_failure("job exited nonzero", exit_reason="timeout")
        assert r["kind"] == "transient"

    def test_exit_reason_auth(self):
        r = classify_failure("gateway refused", exit_reason="auth_permanent")
        assert r["kind"] == "auth" and r["resumable"] is False

    def test_timeout_s_carried_through(self):
        r = classify_failure("timed out", timeout_s=120)
        assert r["timeout_s"] == 120.0

    def test_non_string_error_stringified(self):
        assert classify_failure(42)["kind"] == "unknown"


class TestFormatResumeHint:
    def test_hint_shape(self):
        hint = format_resume_hint(classify_failure("timed out"))
        assert hint.startswith("resume_hint ")
        assert "kind=transient" in hint
        assert "resumable=true" in hint
        assert "backoff=60/240/960" in hint
        assert "attempts=3" in hint

    def test_hint_not_resumable(self):
        hint = format_resume_hint(classify_failure("401 unauthorized"))
        assert "kind=auth" in hint and "resumable=false" in hint
