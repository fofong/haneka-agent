"""Regression: /panel quick-reply panel + /poll native voting (adapter-native commands).

Coverage: panel on/off/Chinese alias, config-driven rows (TELEGRAM_PANEL_ROWS: commas
split rows, pipes split buttons), poll parsing (single/multi/usage echo/passthrough),
vote-answer echo whitelist (unknown polls stay silent). Adapter methods are called with
a stub self; nothing touches the network.
"""

import asyncio
import importlib
import sys
import types

import pytest

from plugins.platforms.telegram import telegram_panel_poll as pp


class _StubBot:
    def __init__(self):
        self.poll_calls = []

    async def send_poll(self, **kw):
        self.poll_calls.append(kw)
        return types.SimpleNamespace(poll=types.SimpleNamespace(id="P1"))


class _Stub:
    """Minimal self: only the members the tested functions touch."""

    name = "telegram"

    def __init__(self):
        self.sent = []
        self._sent_polls = {}
        self._bot = _StubBot()

    async def _send_control_message(self, chat_id, text, *, parse_mode, thread_id, metadata,
                                    reply_markup=None, reply_to_mode=None):
        self.sent.append({"chat_id": chat_id, "text": text, "reply_markup": reply_markup})

    def _thread_kwargs_for_send(self, chat_id, thread_id, metadata, **kw):
        return {}

    def _accept_update(self):
        pass


def _msg(text):
    return types.SimpleNamespace(text=text, chat_id=123, message_thread_id=None)


def _run(stub, text):
    return asyncio.run(pp.maybe_handle_interactive_command(stub, _msg(text)))


@pytest.fixture(autouse=True)
def _real_telegram():
    """tests/gateway/conftest.py installs a session-wide telegram mock in sys.modules;
    this file asserts on real PTB classes, so swap the real package in while it runs."""
    tg = sys.modules.get("telegram")
    if tg is None or getattr(tg, "__file__", None):
        yield  # real (or absent): nothing to do
        return
    saved = {n: m for n, m in sys.modules.items() if n == "telegram" or n.startswith("telegram.")}
    for name in saved:
        del sys.modules[name]
    importlib.invalidate_caches()
    importlib.import_module("telegram")
    try:
        yield
    finally:
        for name in [n for n in sys.modules if n == "telegram" or n.startswith("telegram.")]:
            del sys.modules[name]
        sys.modules.update(saved)


@pytest.fixture(autouse=True)
def _panel_env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_PANEL_ROWS", "🩺 Checkup|🤖 Status,♟️ Theory|📜 History,ℹ️ /help")


def test_panel_on():
    stub = _Stub()
    assert _run(stub, "/panel") is True
    assert len(stub.sent) == 1
    kb = stub.sent[0]["reply_markup"]
    assert kb.resize_keyboard is True
    labels = [b.text for row in kb.keyboard for b in row]
    assert "🩺 Checkup" in labels and "♟️ Theory" in labels and "ℹ️ /help" in labels


def test_panel_rows_default_without_env(monkeypatch):
    monkeypatch.delenv("TELEGRAM_PANEL_ROWS", raising=False)
    assert pp.panel_rows() == (("ℹ️ /help",),)


def test_panel_cn_alias_and_off():
    stub = _Stub()
    assert _run(stub, "/面板") is True
    assert _run(stub, "/panel off") is True
    from telegram import ReplyKeyboardRemove

    assert isinstance(stub.sent[-1]["reply_markup"], ReplyKeyboardRemove)


def test_poll_parse_single_and_multi():
    stub = _Stub()
    assert _run(stub, "/poll lunch|hotpot|sushi|fast") is True
    call = stub._bot.poll_calls[-1]
    assert call["question"] == "lunch" and call["options"] == ["hotpot", "sushi", "fast"]
    assert call["allows_multiple_choice"] is False
    assert stub._sent_polls["P1"] == ("123", "lunch", ("hotpot", "sushi", "fast"))
    assert _run(stub, "/pollm want|A|B") is True
    assert stub._bot.poll_calls[-1]["allows_multiple_choice"] is True


def test_poll_usage_and_passthrough():
    stub = _Stub()
    assert _run(stub, "/poll") is True  # no args -> usage echo, still consumed
    assert "Usage" in stub.sent[-1]["text"]
    assert _run(stub, "/pollx a|b|c") is False  # not our command: pass through
    assert _run(stub, "/help") is False
    assert _run(stub, "/poll only-one|opt") is True  # too few options -> usage
    assert "Usage" in stub.sent[-1]["text"]


def test_poll_answer_echo_whitelist():
    stub = _Stub()
    _run(stub, "/poll lunch|hotpot|sushi|fast")

    async def _answer(poll_id, option_ids, first_name="F"):
        pa = types.SimpleNamespace(poll_id=poll_id, option_ids=option_ids,
                                   user=types.SimpleNamespace(first_name=first_name))
        await pp.handle_poll_answer(stub, types.SimpleNamespace(poll_answer=pa), None)

    asyncio.run(_answer("P1", [1]))
    assert "sushi" in stub.sent[-1]["text"] and "lunch" in stub.sent[-1]["text"]
    n_before = len(stub.sent)
    asyncio.run(_answer("UNKNOWN", [0]))  # unknown poll: silent
    assert len(stub.sent) == n_before
