"""Every route of the proxy against the fake Copilot upstream, and the /stats totals."""

from __future__ import annotations

import json
import socket
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

import pytest

import copilot_proxy as cp
from tests.helpers import (
    CHAT,
    CHAT_SSE,
    DEAD,
    NATIVE,
    NATIVE_SSE,
    STATE,
    USER,
    FakeTokens,
    call,
    captured_log,
    events,
    msg,
    start_proxy,
    tool_history,
)


def test_models_and_native_route(base: str) -> None:
    p = start_proxy(base)
    s, _, b = call(p, "GET", "/v1/models")
    assert (s, len(json.loads(b)["data"])) == (200, 2), "P1 models"
    s, _, b = call(p, "POST", "/v1/messages", msg())
    assert (s, STATE["seen"][-1][0], json.loads(b)["content"][0]["text"]) == (200, "/v1/messages", "ok"), (
        "P2 native plain"
    )
    s, h, b = call(p, "POST", "/v1/messages?beta=true", msg(stream=True))
    assert (s, b, h.get("content-type", "").split(";")[0]) == (200, "".join(NATIVE_SSE), "text/event-stream"), (
        "P3 native stream: forwarded byte for byte"
    )


def test_translated_route(base: str) -> None:
    p = start_proxy(base)
    s, _, b = call(p, "POST", "/v1/messages", msg(CHAT))
    assert (s, STATE["seen"][-1][0], json.loads(b)["content"][0]["text"], json.loads(b)["usage"]) == (
        200,
        "/chat/completions",
        "ok",
        {"input_tokens": 10, "output_tokens": 1},
    ), "P4 translated plain"
    s, _, b = call(p, "POST", "/v1/messages", msg(CHAT, stream=True))
    evs = events(b)
    assert (
        s,
        [d["delta"]["partial_json"] for _, d in evs if d.get("delta", {}).get("type") == "input_json_delta"],
        [d["delta"]["stop_reason"] for e, d in evs if e == "message_delta"],
        [e for e, _ in evs][-1],
        "".join(d["delta"]["text"] for _, d in evs if d.get("delta", {}).get("type") == "text_delta"),
    ) == (200, ['{"city":"Paris"}'], ["tool_use"], "message_stop", "hi"), "P5 translated tool stream"


def test_count_tokens(base: str) -> None:
    p = start_proxy(base)
    s, _, b = call(p, "POST", "/v1/messages/count_tokens", {"model": NATIVE, "messages": USER})
    est = call(p, "POST", "/v1/messages/count_tokens", {"model": CHAT, "messages": USER})
    assert (s, json.loads(b), est[0], json.loads(est[2])["input_tokens"] > 0) == (
        200,
        {"input_tokens": 42},
        200,
        True,
    ), "P6 count_tokens: exact for Claude, estimate otherwise"


def test_initiator(base: str) -> None:
    p = start_proxy(base)
    call(p, "POST", "/v1/messages", msg(messages=tool_history(1)))
    agent = STATE["seen"][-1][2].get("X-Initiator")
    call(p, "POST", "/v1/messages", msg(messages=tool_history(1) + [{"role": "assistant", "content": "a"}] + USER))
    assert (agent, STATE["seen"][-1][2].get("X-Initiator")) == ("agent", "user"), (
        "P7 initiator: tool result = agent, typed follow-up = user"
    )


def test_default_mode_family_mapping(base: str) -> None:
    only = start_proxy(base, any_model=False)
    call(only, "POST", "/v1/messages", msg("claude-opus-4-8-20260101"))
    s, _, _ = call(only, "POST", "/v1/chat/completions", {"model": "gpt-4.1", "messages": USER})
    assert (STATE["seen"][-1][1]["model"], s, len(json.loads(call(only, "GET", "/v1/models")[2])["data"])) == (
        "claude-opus-5.6",
        400,
        3,
    ), "P9 default: family mapping, other models refused on OpenAI routes"


def test_openai_routes_and_health(base: str) -> None:
    p = start_proxy(base)
    s, _, b = call(p, "POST", "/v1/chat/completions", {"model": CHAT, "messages": USER})
    st, _, sb = call(p, "POST", "/v1/chat/completions", {"model": CHAT, "messages": USER, "stream": True})
    assert (s, json.loads(b)["choices"][0]["message"]["content"], st, sb) == (200, "ok", 200, "".join(CHAT_SSE)), (
        "P10 OpenAI chat: plain and stream passed through"
    )
    s, _, b = call(p, "POST", "/v1/responses", {"model": CHAT, "input": "hi"})
    e = call(p, "POST", "/v1/embeddings", {"model": "text-embedding-3-small", "input": "x"})
    assert (s, json.loads(b)["id"], e[0], STATE["seen"][-1][0]) == (200, "r1", 200, "/embeddings"), (
        "P11 OpenAI responses and embeddings"
    )
    assert (
        json.loads(call(p, "GET", "/health")[2])["status"],
        call(p, "HEAD", "/")[0],
        call(p, "OPTIONS", "/v1/messages")[0],
        call(p, "GET", "/nope")[0],
    ) == ("ok", 200, 204, 404), "P12 health, HEAD, OPTIONS, unknown GET"


def test_native_limits_and_headers(base: str) -> None:
    p = start_proxy(base)
    big = msg(max_tokens=100000, thinking={"type": "enabled", "budget_tokens": 80000})
    call(p, "POST", "/v1/messages", big)
    sent = STATE["seen"][-1][1]
    assert (sent["max_tokens"], sent["thinking"], sent["model"]) == (64000, {"type": "adaptive"}, NATIVE), (
        "P13 native: max_tokens kept inside the model limit"
    )
    cp.clamp_output(big, 64000)  # a model that takes a fixed budget
    assert (big["max_tokens"], big["thinking"]["budget_tokens"]) == (64000, 62976), "P13 budget kept below max_tokens"
    hdr = {"anthropic-beta": "a-1, b-2", "anthropic-version": "2023-06-01", "x-secret": "no"}
    call(p, "POST", "/v1/messages", msg(), headers=hdr)
    up = {k.lower(): v for k, v in STATE["seen"][-1][2].items()}
    assert (
        [x.strip() for x in up.get("anthropic-beta", "").split(",")],
        up.get("anthropic-version"),
        "x-secret" in up,
        up.get("authorization"),
        up.get("copilot-integration-id"),
    ) == (["a-1", "b-2"], "2023-06-01", False, "Bearer copilot-test", "vscode-chat"), (
        "P14 native: Anthropic headers forwarded, others not; Copilot identity added"
    )


def test_stats(base: str) -> None:
    p = start_proxy(base)
    call(p, "POST", "/v1/messages", msg(stream=True))
    call(p, "POST", "/v1/messages", msg(CHAT, stream=True))
    call(p, "POST", "/v1/responses", {"model": CHAT, "input": "hi"})
    STATE["script"] = ["400"]
    call(p, "POST", "/v1/messages", msg())
    s, _, b = call(p, "GET", "/stats")
    t = json.loads(b)
    assert (
        s,
        t["requests"],
        t["errors"],
        t["input_tokens"],
        t["cache_read_input_tokens"],
        t["output_tokens"],
        t["cleared_input_tokens"],
        sorted(t["by_route"]),
        t["by_route"]["responses"]["input_tokens"],
    ) == (200, 4, 1, 7 + 10 + 11, 90, 3 + 5 + 2, 500, ["native", "responses", "translate"], 11), (
        "P8 stats: tokens read from every route's answer"
    )


def test_stats_count_streams_that_break_off(base: str, tmp_path: Path) -> None:
    log = tmp_path / "usage.jsonl"
    p = start_proxy(base, usage=cp.UsageLog(str(log)))
    STATE["script"] = ["dies-in-an-event", "stream-cut", "long-tool-call"]
    call(p, "POST", "/v1/messages", msg(stream=True))
    call(p, "POST", "/v1/messages", msg(CHAT, stream=True))
    body = json.dumps({"model": CHAT, "messages": USER, "stream": True}).encode()
    with socket.create_connection(p.server_address, timeout=10) as s:  # this client leaves
        head = b"POST /v1/chat/completions HTTP/1.1\r\nHost: localhost\r\nContent-Length: %d\r\n\r\n"
        s.sendall(head % len(body) + body)
        assert s.recv(65536).startswith(b"HTTP/1.1 200")
    end = time.monotonic() + 5
    while p.usage.snapshot()["requests"] < 3 and time.monotonic() < end:
        time.sleep(0.02)
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    assert [(r["route"], r["status"], r["usage"]["input_tokens"]) for r in rows] == [
        ("native", 502, 7),
        ("translate", 502, 0),
        ("chat/completions", 499, 0),
    ]
    assert (p.usage.snapshot()["requests"], p.usage.snapshot()["errors"]) == (3, 2)


def test_client_that_left_before_the_answer_began_is_recorded_as_gone(
    base: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def gone(*_args: Any) -> None:
        raise ConnectionResetError(104, "Connection reset by peer")

    end = BaseHTTPRequestHandler.end_headers
    p = start_proxy(base, usage=cp.UsageLog(None))
    rows: list[dict[str, Any]] = []
    monkeypatch.setattr(p.usage, "record", lambda **row: rows.append(row))
    monkeypatch.setattr(BaseHTTPRequestHandler, "end_headers", lambda self: gone() if self.server is p else end(self))
    call(p, "POST", "/v1/messages", msg(stream=True))
    assert [row["status"] for row in rows] == [499]


def test_count_tokens_falls_back_to_the_estimate(base: str) -> None:
    p = start_proxy(base)
    count = {"model": NATIVE, "messages": [{"role": "user", "content": "x" * 370}]}
    STATE["script"] = ["400"]
    refused = call(p, "POST", "/v1/messages/count_tokens", count)
    p.tm = FakeTokens(DEAD)  # Copilot cannot be reached any more
    unreachable = call(p, "POST", "/v1/messages/count_tokens", count)
    assert (refused[0], unreachable[0]) == (200, 200)
    assert 100 < json.loads(refused[2])["input_tokens"] == json.loads(unreachable[2])["input_tokens"] < 120


def test_token_count_is_answered_once_when_the_client_has_left(base: str, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[Any] = []

    def gone(_self: Any, _status: int, body: Any, _extra: Any = None) -> None:
        sent.append(body)
        raise cp.ClientGone("client gone")

    monkeypatch.setattr(cp.Handler, "_send_json", gone)
    call(start_proxy(base), "POST", "/v1/messages/count_tokens", {"model": NATIVE, "messages": USER})
    assert sent == [{"input_tokens": 42}]


def test_a_bug_in_the_proxy_is_answered_with_500(base: str, monkeypatch: pytest.MonkeyPatch) -> None:
    p = start_proxy(base)

    def broken(_requested: str) -> str:
        raise RuntimeError("catalog broke")

    monkeypatch.setattr(p.catalog, "resolve_model", broken)
    with captured_log() as log:
        s, _, b = call(p, "POST", "/v1/messages", msg())
        openai = call(p, "POST", "/v1/chat/completions", {"model": CHAT, "messages": USER})
    assert (s, json.loads(b)["error"]) == (
        500,
        {"type": "api_error", "message": "Proxy error: RuntimeError: catalog broke"},
    )
    assert (openai[0], json.loads(openai[2])["error"]["message"]) == (500, "Proxy error: RuntimeError: catalog broke")
    assert "Traceback" in log.getvalue()  # the operator sees where it happened
    assert call(p, "GET", "/health")[0] == 200


def test_client_hears_pings_while_a_tool_call_is_held_back(base: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cp, "PING_SECONDS", 0.0, raising=False)
    _, _, b = call(start_proxy(base), "POST", "/v1/messages", msg(CHAT, stream=True))
    names = [e for e, _ in events(b)]
    assert names.index("content_block_delta") < names.index("ping") < len(names) - 1
    monkeypatch.setattr(cp, "PING_SECONDS", 5.0, raising=False)
    _, _, b = call(start_proxy(base), "POST", "/v1/messages", msg(CHAT, stream=True))
    assert "ping" not in [e for e, _ in events(b)]


def test_cancelled_client_ends_a_long_tool_call_upstream(base: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cp, "PING_SECONDS", 0.05, raising=False)
    proxy = start_proxy(base)
    STATE["script"] = ["long-tool-call"]
    body = json.dumps(msg(CHAT, stream=True)).encode()
    with socket.create_connection(proxy.server_address, timeout=10) as s:
        s.sendall(b"POST /v1/messages HTTP/1.1\r\nHost: localhost\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
        assert s.recv(65536).startswith(b"HTTP/1.1 200")
    seen = -1
    while seen != STATE["pieces"]:  # until Copilot stops sending
        seen = STATE["pieces"]
        time.sleep(0.2)
    assert seen < 250, "Copilot kept writing the whole answer for a client that was gone"


def test_manual_approval_keeps_token_counts_local(base: str) -> None:
    p = start_proxy(base)
    p.guard = cp.RequestGuard(None, False, manual_approval=True)
    start = len(STATE["seen"])
    s, _, b = call(p, "POST", "/v1/messages/count_tokens", {"model": NATIVE, "messages": USER})
    assert (s, json.loads(b)["input_tokens"] != 42, STATE["seen"][start:]) == (200, True, [])
