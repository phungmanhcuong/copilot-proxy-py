"""Malformed requests, request framing, Host / Origin checks and the client key."""

from __future__ import annotations

import socket
import time
from typing import Any

import pytest

import copilot_proxy as cp
from tests.helpers import CHAT, NATIVE, STATE, USER, call, msg, raw_call, raw_exchange, start_proxy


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


def test_chunk_size_line() -> None:
    assert (cp.chunk_size(b"1a\r\n"), cp.chunk_size(b"A;name=value\r\n"), cp.chunk_size(b"0\r\n")) == (26, 10, 0)
    for line in (b"", b"5\n", b"\r\n", b"-5\r\n", b"0x5\r\n"):
        with pytest.raises(cp.Reject) as refused:
            cp.chunk_size(line)
        assert (refused.value.status, refused.value.close) == (400, True), line


def test_bad_body_ends_the_connection() -> None:
    refused = cp.bad_body(413, "too large")
    assert (refused.status, refused.message, refused.close, refused.headers) == (413, "too large", True, None)


def half_closed_call(proxy: Any, request: bytes) -> int:
    """Send raw bytes, then end the sending side: the status of the answer to a request that stops early."""
    with socket.create_connection(("127.0.0.1", proxy.server_address[1]), timeout=10) as s:
        s.sendall(request)
        s.shutdown(socket.SHUT_WR)
        head = s.recv(4096)
    return int(head.split()[1]) if head.startswith(b"HTTP/") else 0


def test_request_bodies_that_stop_early_or_grow_too_large(base: str, monkeypatch: pytest.MonkeyPatch) -> None:
    p = start_proxy(base)
    head = b"POST /v1/messages HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
    chunked = head + b"Transfer-Encoding: chunked\r\n\r\n"
    assert (
        raw_call(p, b"POST /v1/nope HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"),
        half_closed_call(p, head + b"Content-Length: 50\r\n\r\n{}"),
        raw_call(p, chunked + b"5\r\nabcdeX\n"),
        half_closed_call(p, chunked + b"5\r\nab"),
    ) == (404, 400, 400, 400), "no body at all; body shorter than Content-Length; chunk without its end; short chunk"
    monkeypatch.setattr(cp, "MAX_BODY", 10)
    assert raw_call(p, chunked + b"8\r\n12345678\r\n8\r\n12345678\r\n0\r\n\r\n") == 413, "chunks over the size limit"


def test_unread_trailers_end_the_connection(base: str) -> None:
    p = start_proxy(base)
    ok = b'{"model":"%s","max_tokens":10,"messages":[{"role":"user","content":"x"}]}' % NATIVE.encode()
    head = b"POST /v1/messages HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
    body = b"Transfer-Encoding: chunked\r\n\r\n" + b"%x\r\n%s\r\n0\r\n" % (len(ok), ok)
    health = b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
    few = raw_exchange(p, head + body + b"X-A: 1\r\n\r\n" + health, quiet=0.5)
    many = raw_exchange(p, head + body + b"X-A: 1\r\n" * 70 + b"\r\n" + health, quiet=0.5)
    assert (few.count(b"HTTP/1.1 200"), many.count(b"HTTP/1.1 200")) == (2, 1), (
        "after 64 trailer lines the answer is sent and the connection is not used again"
    )


def test_refusal_reaches_a_client_that_sends_its_whole_body_first(base: str) -> None:
    p = start_proxy(base)
    p.auth_token = "K"
    big = b"x" * 5_000_000
    refused = call(p, "POST", "/v1/messages", big)  # call() gives 0 when the connection breaks
    too_large = call(p, "POST", "/v1/messages", big, {"x-api-key": "K", "Content-Length": str(cp.MAX_BODY + 1)})
    assert (refused[0], too_large[0]) == (401, 413)


def test_refused_request_without_a_body_is_closed_at_once(base: str) -> None:
    p = start_proxy(base)
    p.auth_token = "K"
    with socket.create_connection(p.server_address, timeout=2) as s:  # the client keeps its side open
        s.sendall(b"GET /stats HTTP/1.1\r\nHost: localhost\r\n\r\n")
        while s.recv(65536):
            pass
        s.settimeout(0.5)
        with pytest.raises(OSError):  # closed, not only its sending side: writing fails
            for _ in range(20):
                s.sendall(b"x")
                time.sleep(0.02)


def test_unreadable_request_target_gets_an_answer(base: str) -> None:
    assert raw_call(start_proxy(base), b"GET http://[ HTTP/1.1\r\nHost: localhost\r\n\r\n") == 404
