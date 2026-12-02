"""Regression: standalone Telegram sends swap to a fallback proxy (TELEGRAM_PROXY_FALLBACK)
only when the primary leg fails PRE-REQUEST.

A pre-request failure (connect / proxy handshake) provably never sent the request, so
retrying over a second, independent egress carries zero duplicate risk. Timeouts and
disconnects-after-send must NEVER swap — the message may already have been delivered.
"""

import asyncio

import pytest

from plugins.platforms.telegram.standalone import _send_telegram_message_with_retry


class _FakeBot:
    """Raises each queued result in order; keeps repeating the last one once drained
    (the OSS retry loop may re-try the primary leg after a failed fallback swap)."""

    def __init__(self, results):
        self._results = list(results)
        self.calls = 0
        self._tg_fallback_bot: _FakeBot | None = None

    async def send_message(self, **kwargs):
        self.calls += 1
        r = self._results.pop(0) if len(self._results) > 1 else self._results[0]
        if isinstance(r, Exception):
            raise r
        return r


def _run(coro):
    return asyncio.run(coro)


def test_pre_request_connecterror_swaps_to_fallback_once():
    primary = _FakeBot([Exception("All connection attempts failed")])
    primary._tg_fallback_bot = _FakeBot(["sent-via-fallback"])
    out = _run(_send_telegram_message_with_retry(primary, chat_id=1, text="x"))
    assert out == "sent-via-fallback"
    assert primary.calls == 1


def test_timeout_never_swaps_may_have_been_delivered():
    primary = _FakeBot([Exception("timed out")])
    fb = _FakeBot(["should-not-be-called"])
    primary._tg_fallback_bot = fb
    with pytest.raises(Exception, match="timed out"):
        _run(_send_telegram_message_with_retry(primary, chat_id=1, text="x"))
    assert fb.calls == 0


def test_server_disconnected_never_swaps_response_lost():
    primary = _FakeBot([Exception("Server disconnected without sending a response")])
    fb = _FakeBot(["should-not-be-called"])
    primary._tg_fallback_bot = fb
    with pytest.raises(Exception, match="disconnected"):
        _run(_send_telegram_message_with_retry(primary, chat_id=1, text="x"))
    assert fb.calls == 0


def test_both_legs_down_raises_original_classification():
    primary = _FakeBot([Exception("All connection attempts failed")])
    primary._tg_fallback_bot = _FakeBot([Exception("All connection attempts failed")])
    with pytest.raises(Exception, match="All connection attempts failed"):
        _run(_send_telegram_message_with_retry(primary, chat_id=1, text="x"))


def test_no_fallback_attached_behaves_as_before():
    primary = _FakeBot([Exception("All connection attempts failed")])
    with pytest.raises(Exception, match="All connection attempts failed"):
        _run(_send_telegram_message_with_retry(primary, chat_id=1, text="x"))


def test_proxyerror_malformed_reply_is_pre_request():
    primary = _FakeBot([Exception("ProxyError('Malformed reply')")])
    primary._tg_fallback_bot = _FakeBot(["ok"])
    assert _run(_send_telegram_message_with_retry(primary, chat_id=1, text="x")) == "ok"
