"""Adapter-native interactive commands: ``/panel`` quick-reply keyboard and ``/poll`` native voting.

Panel button labels are operator-config driven (``TELEGRAM_PANEL_ROWS``: commas split rows,
pipes split buttons) — nothing environment-specific is hardcoded here. Vote echoes are
chat-visible only (v1 boundary: decision prompts keep using the clarify inline buttons).

PTB 22.6 notes: ``ReplyKeyboardMarkup`` has no ``persistent`` kwarg (the default
``one_time_keyboard=False`` keeps the keyboard up); the placeholder kwarg is
``input_field_placeholder``.
"""

import logging
import os

logger = logging.getLogger(__name__)

_SENT_POLLS_CAP = 50
_DEFAULT_PANEL_ROWS = (("ℹ️ /help",),)


def panel_rows():
    """Panel buttons from ``TELEGRAM_PANEL_ROWS`` (rows split on commas, buttons on pipes);
    falls back to a single generic ``/help`` button when unset."""
    raw = (os.getenv("TELEGRAM_PANEL_ROWS") or "").strip()
    if not raw:
        return _DEFAULT_PANEL_ROWS
    rows = tuple(
        tuple(b.strip() for b in row.split("|") if b.strip())
        for row in raw.split(",")
    )
    rows = tuple(row for row in rows if row)
    return rows or _DEFAULT_PANEL_ROWS


async def maybe_handle_interactive_command(adapter, msg) -> bool:
    """Intercept ``/panel`` / ``/poll`` commands; ``True`` = consumed (skip command dispatch).

    Panel buttons come back as plain text through the normal text path; polls are native
    ``sendPoll`` with the poll id whitelisted for the answer echo below.
    """
    from telegram import KeyboardButton, ReplyKeyboardMarkup, ReplyKeyboardRemove
    from plugins.platforms.telegram.telegram_ids import normalize_telegram_chat_id

    text = (msg.text or "").strip()
    low = text.lower()
    chat_id = str(msg.chat_id)
    thread_id = str(msg.message_thread_id) if getattr(msg, "message_thread_id", None) else None
    if low in ("/panel", "/面板"):
        kb = ReplyKeyboardMarkup(
            [[KeyboardButton(b) for b in row] for row in panel_rows()],
            resize_keyboard=True,
            input_field_placeholder="Tap a button or type a message",
        )
        await adapter._send_control_message(
            chat_id, "🎛️ Quick panel enabled (/panel off to remove)",
            parse_mode=None, thread_id=thread_id, metadata=None, reply_markup=kb)
        return True
    if low in ("/panel off", "/面板 关闭"):
        await adapter._send_control_message(
            chat_id, "🎛️ Quick panel removed",
            parse_mode=None, thread_id=thread_id, metadata=None, reply_markup=ReplyKeyboardRemove())
        return True
    first = low.split(None, 1)[0] if low else ""
    if first in ("/poll", "/pollm"):
        multi = first == "/pollm"
        body = text.split(None, 1)[1] if " " in text else ""
        parts = [p.strip() for p in body.split("|") if p.strip()]
        if len(parts) >= 3:
            question, options = parts[0][:300], parts[1:10]
            try:
                poll = await adapter._bot.send_poll(
                    chat_id=normalize_telegram_chat_id(chat_id),
                    question=question, options=options, allows_multiple_choice=multi,
                    **adapter._thread_kwargs_for_send(chat_id, thread_id, None))
                polls = getattr(adapter, "_sent_polls", None)
                if polls is None:
                    polls = adapter._sent_polls = {}
                polls[poll.poll.id] = (chat_id, question, tuple(options))
                while len(polls) > _SENT_POLLS_CAP:
                    polls.pop(next(iter(polls)))
            except Exception as exc:
                logger.warning("[%s] send_poll failed: %s", adapter.name, exc)
                await adapter._send_control_message(
                    chat_id, f"⚠️ Poll send failed: {exc}",
                    parse_mode=None, thread_id=thread_id, metadata=None)
            return True
        await adapter._send_control_message(
            chat_id, "Usage: /poll question|option1|option2[|...] (/pollm for multi-select)",
            parse_mode=None, thread_id=thread_id, metadata=None)
        return True
    return False


async def handle_poll_answer(adapter, update, context) -> None:
    """Echo votes for polls this adapter sent (poll_id whitelist); unknown polls stay silent."""
    pa = update.poll_answer
    if not pa or not pa.poll_id:
        return
    adapter._accept_update()
    info = getattr(adapter, "_sent_polls", {}).get(pa.poll_id)
    if not info:
        return
    chat_id, question, options = info
    labels = ", ".join(options[i] for i in sorted(pa.option_ids) if i < len(options))
    voter = pa.user.first_name if pa.user and pa.user.first_name else "vote"
    await adapter._send_control_message(
        chat_id, f"🗳️ {voter} voted “{labels}” ({question})",
        parse_mode=None, thread_id=None, metadata=None)
