"""Regression: a message truncated mid inline-code span must not silently degrade.

An odd number of single backticks outside fences makes Telegram MarkdownV2 mis-pair
spans and reject the send ("character '(' is reserved"), which used to drop the whole
message to plain text. ``_balance_code_spans`` removes the trailing unpaired backtick
so the rest of the formatting survives.
"""

from plugins.platforms.telegram.standalone import _balance_code_spans, _telegram_format


def test_balanced_text_untouched():
    text = "see `foo()` and `bar()` for details"
    assert _balance_code_spans(text) == text


def test_trailing_unpaired_backtick_dropped():
    text = "report: `alpha()` runs, then `beta("
    out = _balance_code_spans(text)
    assert out == "report: `alpha()` runs, then beta("
    assert out.count("`") % 2 == 0


def test_backticks_inside_fences_ignored():
    text = "```python\nx = `weird\n```"
    assert _balance_code_spans(text) == text


def test_multiline_drops_only_the_last_unpaired():
    text = "line1 `a`\nline2 `b\nline3 tail"
    out = _balance_code_spans(text)
    assert out == "line1 `a`\nline2 b\nline3 tail"


def test_telegram_format_balances_before_markdownv2():
    """A truncated code span reaches MarkdownV2 balanced (no silent plain-text degrade)."""
    formatted, _parse_mode, has_html = _telegram_format("status `ok`, tail `trunc")
    assert has_html is False
    assert "`trunc" not in formatted
    assert "ok" in formatted
