"""Wire-protocol compat tests: X-Haneka-* canonical, X-Hermes-* legacy fallback; env bridge."""

from starlette.datastructures import Headers

from hermes_wire import (
    bridge_desktop_env,
    header_get,
    header_getlist,
    header_has,
    pair_legacy_headers,
)


def test_header_get_prefers_hasu():
    headers = Headers({"X-Haneka-Session-Id": "new", "X-Hermes-Session-Id": "old"})
    assert header_get(headers, "Session-Id") == "new"


def test_header_get_falls_back_to_legacy():
    headers = Headers({"X-Hermes-Session-Id": "old"})
    assert header_get(headers, "Session-Id") == "old"


def test_header_get_empty_hasu_falls_back():
    headers = Headers({"X-Haneka-Session-Id": "", "X-Hermes-Session-Id": "old"})
    assert header_get(headers, "Session-Id") == "old"


def test_header_get_missing_returns_default():
    assert header_get(Headers({}), "Session-Id") == ""
    assert header_get(Headers({}), "Session-Id", "dflt") == "dflt"


def test_header_get_case_insensitive():
    headers = Headers({"x-hasu-session-token": "t"})
    assert header_get(headers, "Session-Token") == "t"


def test_header_getlist_hasu_leads():
    headers = Headers(
        {"X-Hermes-Gateway-Ticket": "old", "X-Haneka-Gateway-Ticket": "new"}
    )
    assert header_getlist(headers, "Gateway-Ticket") == ["new", "old"]


def test_header_has_both_spellings():
    assert header_has(Headers({"x-hermes-gateway-ticket": "a"}), "Gateway-Ticket")
    assert header_has(Headers({"x-hasu-gateway-ticket": "a"}), "Gateway-Ticket")
    assert not header_has(Headers({}), "Gateway-Ticket")


def test_pair_legacy_headers_twins_every_hasu_key():
    paired = pair_legacy_headers(
        {"X-Haneka-Session-Id": "s", "X-Haneka-Session-Key": "k", "Other": "x"}
    )
    assert paired["X-Hermes-Session-Id"] == "s"
    assert paired["X-Hermes-Session-Key"] == "k"
    assert paired["Other"] == "x"


def test_pair_legacy_headers_keeps_explicit_legacy_value():
    paired = pair_legacy_headers(
        {"X-Haneka-Session-Id": "new", "X-Hermes-Session-Id": "explicit"}
    )
    assert paired["X-Hermes-Session-Id"] == "explicit"


def test_bridge_desktop_env_new_wins_and_legacy_survives():
    env = {
        "HANEKA_DESKTOP_USER_DATA_DIR": "/new",
        "HERMES_DESKTOP_USER_DATA_DIR": "/old",
        "HERMES_DESKTOP_VARIANT": "dev",
        "UNRELATED": "x",
    }
    bridge_desktop_env(env)
    assert env["HERMES_DESKTOP_USER_DATA_DIR"] == "/new"  # HANEKA wins
    assert env["HERMES_DESKTOP_VARIANT"] == "dev"  # legacy-only untouched
    assert env["UNRELATED"] == "x"
    assert "HANEKA_DESKTOP_UNRELATED" not in env


def test_bridge_desktop_env_maps_hermes_name():
    env = {"HANEKA_DESKTOP_HERMES": "/bin/hasu", "HANEKA_DESKTOP_ISOLATED_BACKEND": "1"}
    bridge_desktop_env(env)
    assert env["HERMES_DESKTOP_HERMES"] == "/bin/hasu"
    assert env["HERMES_DESKTOP_ISOLATED_BACKEND"] == "1"
