"""Copilot errors, retries, fallback to the translated route, unreachable upstream."""

from __future__ import annotations

import json

import pytest

import copilot_proxy as cp
from tests.helpers import CHAT, DEAD, NATIVE, STATE, USER, BrokenTokens, call, events, msg, seen_since, start_proxy


def test_rate_limited_by_copilot(base: str) -> None:
    p = start_proxy(base)
    STATE["script"] = ["429"]
    s, h, b = call(p, "POST", "/v1/messages", msg())
    assert (s, h.get("retry-after"), h.get("x-request-id"), "slow down" in b) == (429, "7", "req-1", True), (
        "E1 native 429: status, Retry-After and body passed on"
    )
    STATE["script"] = ["429"]
    s, h, b = call(p, "POST", "/v1/messages", msg(CHAT))
    assert (s, h.get("retry-after"), json.loads(b)["error"]["type"]) == (429, "7", "rate_limit_error"), (
        "E2 translated 429: Anthropic error shape with Retry-After"
    )


def test_copilot_401_refreshes_the_token_once(base: str) -> None:
    p = start_proxy(base)
    STATE["script"], mark = ["401"], len(STATE["seen"])
    s, _, _ = call(p, "POST", "/v1/messages", msg())
    assert (s, len(seen_since(mark)), p.tm.refreshes) == (200, 2, 1), (
        "E3 Copilot 401: one token refresh, then the answer"
    )


def test_native_route_refused_falls_back(base: str) -> None:
    p = start_proxy(base)
    STATE["script"], mark = ["404"], len(STATE["seen"])
    s, _, b = call(p, "POST", "/v1/messages", msg(stream=True))
    assert (s, [x[0] for x in seen_since(mark)], events(b)[-1][0]) == (
        200,
        ["/v1/messages", "/chat/completions"],
        "message_stop",
    ), "E4 native route refused: falls back to the translated route"


def test_real_400_goes_back_unchanged(base: str) -> None:
    p = start_proxy(base)
    STATE["script"], mark = ["400"], len(STATE["seen"])
    s, _, b = call(p, "POST", "/v1/messages", msg())
    assert (s, "prompt is too long" in b, len(seen_since(mark))) == (400, True, 1), (
        "E5 a real 400 goes back unchanged, no second request"
    )


def test_errors_on_the_translated_route(base: str) -> None:
    p = start_proxy(base)
    STATE["script"] = ["not-json"]
    assert call(p, "POST", "/v1/messages", msg(CHAT))[0] == 502, "E6 unreadable 200 from Copilot"
    STATE["script"] = ["stream-error"]
    s, _, b = call(p, "POST", "/v1/messages", msg(CHAT, stream=True))
    assert (s, "event: error" in b, "boom" in b, "event: message_stop" in b) == (200, True, True, False), (
        "E7 error inside a translated stream becomes an error event"
    )
    STATE["script"] = ["stream-cut"]
    s, _, b = call(p, "POST", "/v1/messages", msg(CHAT, stream=True))
    assert (s, "event: error" in b, "event: message_stop" in b) == (200, True, False), (
        "E8 a translated stream that stops early is not reported as complete"
    )


def test_retries(base: str, monkeypatch: pytest.MonkeyPatch) -> None:
    p = start_proxy(base)
    monkeypatch.setattr(cp, "RETRIES", 1)
    STATE["script"], mark = ["429-now"], len(STATE["seen"])
    first = (call(p, "POST", "/v1/messages", msg())[0], len(seen_since(mark)))
    STATE["script"], mark = ["429-long"], len(STATE["seen"])
    assert (first, call(p, "POST", "/v1/messages", msg())[0], len(seen_since(mark))) == ((200, 2), 429, 1), (
        "E9 COPILOT_PROXY_RETRIES=1: retried on a short wait, not on a long one"
    )


def test_token_exchange_fails(base: str) -> None:
    broken = start_proxy(base)
    broken.tm = BrokenTokens(base)
    chat = {"model": CHAT, "messages": USER}
    assert (call(broken, "POST", "/v1/messages", msg())[0], call(broken, "POST", "/v1/chat/completions", chat)[0]) == (
        502,
        502,
    ), "E10 the token exchange fails"


def test_copilot_unreachable() -> None:
    only = start_proxy(DEAD, any_model=False, load=False)
    assert (
        call(only, "GET", "/v1/models")[0],
        call(only, "POST", "/v1/messages", msg())[0],
        call(only, "POST", "/v1/messages/count_tokens", {"model": NATIVE, "messages": USER})[0],
    ) == (200, 502, 200), "U1 default mode, Copilot unreachable: model list still served, messages 502, count estimated"
    full = start_proxy(DEAD, any_model=True, load=False)
    assert (call(full, "GET", "/v1/models")[0], call(full, "POST", "/v1/messages", msg())[0]) == (502, 502), (
        "U2 --any-model, Copilot unreachable"
    )


def test_github_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    only = start_proxy(DEAD, any_model=False, load=False)
    monkeypatch.setattr(cp, "GITHUB_API_BASE_URL", DEAD)
    assert call(only, "GET", "/usage")[0] == 502, "U3 /usage, GitHub unreachable"


def test_model_list_failed_at_start(base: str) -> None:
    STATE["models_ok"] = False
    late = start_proxy(base, any_model=False)
    STATE["models_ok"] = True
    late.catalog._retry_at = 0.0  # skip the one-minute pause between attempts
    call(late, "POST", "/v1/messages", msg())
    assert STATE["seen"][-1][0] == "/v1/messages", "C1 the model list failed at start: the native route comes back"


def test_stream_error_text() -> None:
    assert (str(cp.stream_error({"message": "boom", "code": 1})), str(cp.stream_error("overloaded"))) == (
        "Copilot error in the stream: boom",
        "Copilot error in the stream: overloaded",
    )
    assert isinstance(cp.stream_error({}), cp.UpstreamError)


def test_request_the_translator_cannot_read(base: str) -> None:
    p = start_proxy(base)
    mark = len(STATE["seen"])
    s, _, b = call(p, "POST", "/v1/messages", msg(CHAT, tools=5))
    assert (s, "Invalid request" in b, len(seen_since(mark))) == (400, True, 0), (
        "a request that cannot be translated is refused before anything goes to Copilot"
    )


def test_quota_error_keeps_its_type_and_the_advice_not_to_retry(base: str) -> None:
    p = start_proxy(base)
    STATE["script"] = ["402"]
    s, h, b = call(p, "POST", "/v1/messages", msg(CHAT))
    assert (s, h.get("x-should-retry"), json.loads(b)["error"]) == (
        402,
        "false",
        {"type": "billing_error", "message": "quota exceeded"},
    )


def test_native_stream_that_breaks_off_inside_an_event_ends_in_a_readable_error(base: str) -> None:
    STATE["script"] = ["dies-in-an-event"]
    s, _, b = call(start_proxy(base), "POST", "/v1/messages", msg(stream=True))
    # events() parses the JSON of every event, as Claude Code does
    assert (s, [e for e, _ in events(b)], events(b)[-1][1]["error"]["type"]) == (
        200,
        ["message_start", "error"],
        "api_error",
    )
