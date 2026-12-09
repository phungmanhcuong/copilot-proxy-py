"""Malformed requests, request framing, Host / Origin checks and the client key."""

from __future__ import annotations

import pytest

import copilot_proxy as cp
from tests.helpers import CHAT, NATIVE, STATE, USER, call, msg, raw_call, start_proxy


def test_malformed_requests(base: str) -> None:
    p = start_proxy(base)
    assert call(p, "POST", "/v1/messages", b"{bad")[0] == 400, "F1 bad JSON"
    assert call(p, "POST", "/v1/messages", {"model": NATIVE, "messages": None})[0] == 400, "F2 messages null"
    assert call(p, "POST", "/v1/nope", {})[0] == 404, "F3 unknown route"
    assert call(p, "GET", "/token")[0] == 403, "F4 /token disabled"
    assert call(p, "GET", "/v1/models", headers={"Origin": "https://evil.example"})[0] == 403, "F5 foreign Origin"
    assert call(p, "GET", "/v1/models", headers={"Host": "evil.example"})[0] == 403, "F6 foreign Host"
    assert call(p, "POST", "/v1/messages", msg(CHAT, max_tokens="abc"))[0] == 400, "F7 bad max_tokens, translated route"
    assert call(p, "POST", "/v1/messages", msg(CHAT, messages=["hi"]))[0] == 400, (
        "F8 non-object message, translated route"
    )


def test_client_key(base: str) -> None:
    p = start_proxy(base)
    p.auth_token = "k"
    assert (
        call(p, "GET", "/v1/models")[0],
        call(p, "GET", "/v1/models", headers={"x-api-key": "k"})[0],
        call(p, "GET", "/v1/models", headers={"Authorization": "Bearer k"})[0],
        call(p, "GET", "/v1/models", headers={"Authorization": "Bearer wrong"})[0],
        call(p, "GET", "/health")[0],
    ) == (401, 200, 200, 401, 200), "F9 client key"


def test_bad_bodies(base: str) -> None:
    p = start_proxy(base)
    inf = b'{"model":"%s","max_tokens":1e999,"messages":[{"role":"user","content":"x"}]}'
    assert [call(p, "POST", "/v1/messages", inf % m.encode())[0] for m in (CHAT, NATIVE)] == [400, 400], (
        "F10 max_tokens out of range, both routes"
    )
    assert call(p, "POST", "/v1/messages", b"[" * 100000)[0] == 400, "F11 JSON nested 100,000 deep"
    assert (
        call(p, "POST", "/v1/messages/count_tokens", {"model": CHAT, "messages": None})[0],
        call(p, "POST", "/v1/messages/count_tokens", {"model": CHAT, "messages": 5})[0],
    ) == (400, 400), "F12 count_tokens without a messages list"
    assert call(p, "POST", "/v1/messages", b"[1,2]")[0] == 400, "F13 body is not an object"


def test_request_framing(base: str) -> None:
    p = start_proxy(base)
    ok = b'{"model":"%s","max_tokens":10,"messages":[{"role":"user","content":"x"}]}' % NATIVE.encode()
    head = b"POST /v1/messages HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
    chunked = head + b"Transfer-Encoding: chunked\r\n\r\n" + b"%x\r\n%s\r\n0\r\n\r\n" % (len(ok), ok)
    assert (
        raw_call(p, chunked),
        raw_call(p, head + b"Transfer-Encoding: chunked\r\n\r\nzz\r\n"),
        raw_call(p, head + b"Content-Length: 5\r\nContent-Length: 6\r\n\r\nabcdef"),
        raw_call(p, head + b"Transfer-Encoding: gzip\r\n\r\n"),
    ) == (200, 400, 400, 400), "F14 request framing: chunked body, bad chunk size, two lengths, unknown coding"


def test_body_over_size_limit(base: str, monkeypatch: pytest.MonkeyPatch) -> None:
    p = start_proxy(base)
    monkeypatch.setattr(cp, "MAX_BODY", 100)
    assert call(p, "POST", "/v1/messages", msg(messages=USER * 20))[0] == 413, "F15 body over the size limit"


def test_lone_surrogate_passes_both_ways(base: str) -> None:
    p = start_proxy(base)
    lone = b'{"model":"%s","max_tokens":10,"messages":[{"role":"user","content":"x\\ud83d"}]}'
    native = call(p, "POST", "/v1/messages", lone % NATIVE.encode())[0]
    got_native = STATE["seen"][-1][1]["messages"][0]["content"]
    translated = call(p, "POST", "/v1/messages", lone % CHAT.encode())[0]
    STATE["script"] = ["surrogate-reply"]
    reply = call(p, "POST", "/v1/messages", msg(CHAT))[0]
    assert (native, got_native, translated, STATE["seen"][-2][1]["messages"][0]["content"], reply) == (
        200,
        "x\ud83d",
        200,
        "x\ud83d",
        200,
    ), "F16 half an emoji in the text (lone surrogate) passes both ways"


def test_allowed_origin(base: str) -> None:
    cors = start_proxy(base)
    cors.cors_origins = {"https://app.example"}
    s, h, _ = call(cors, "GET", "/v1/models", headers={"Origin": "https://app.example"})
    assert (
        s,
        h.get("access-control-allow-origin"),
        call(cors, "GET", "/v1/models", headers={"Origin": "https://evil.example"})[0],
    ) == (200, "https://app.example", 403), "F17 allowed Origin gets the CORS header; another one is still refused"
