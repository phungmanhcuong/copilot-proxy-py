"""Shared fakes for the tests: a fake Copilot upstream on 127.0.0.1 and the calls that drive a proxy against it.
No network, no login, no Copilot quota."""

from __future__ import annotations

import contextlib
import http.client
import io
import itertools
import json
import logging
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler
from typing import Any, Iterable, Iterator, Optional

import copilot_proxy as cp

NATIVE, CHAT = "claude-sonnet-5.6", "gpt-test"
USER = [{"role": "user", "content": "Say ok"}]
DEAD = "http://127.0.0.1:1"  # nothing listens here: connection refused at once
LOCK = threading.Lock()
MODELS = [
    {
        "id": NATIVE,
        "capabilities": {"type": "chat", "limits": {"max_output_tokens": 64000, "max_prompt_tokens": 200000}},
        "supported_endpoints": ["/v1/messages", "/chat/completions"],
    },
    {"id": CHAT, "capabilities": {"type": "chat"}, "supported_endpoints": ["/chat/completions"]},
]
# `script`: one entry per upstream POST, consumed in order ("" = answer normally)
STATE: dict[str, Any] = {"models_ok": True, "models": MODELS, "seen": [], "script": [], "conns": 0}
SERVERS: list[Any] = []  # every server a test started; stop_servers() ends them

NATIVE_SSE = [
    'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":7,'
    '"cache_read_input_tokens":90}}}\n\n',
    'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta",'
    '"text":"ok"}}\n\n',
    'event: message_delta\ndata: {"type":"message_delta","usage":{"output_tokens":3},"context_management":'
    '{"applied_edits":[{"type":"clear_tool_uses_20250919","cleared_input_tokens":500}]}}\n\n',
    'event: message_stop\ndata: {"type":"message_stop"}\n\n',
]


def chat_chunk(delta: dict[str, Any], finish: Optional[str] = None) -> str:
    chunk = {"id": "c1", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    return "data: " + json.dumps(chunk) + "\n\n"


CHAT_SSE = [
    chat_chunk({"content": "hi"}),
    chat_chunk(
        {"tool_calls": [{"index": 0, "id": "call_1", "function": {"name": "get_weather", "arguments": '{"city":'}}]}
    ),
    chat_chunk({"tool_calls": [{"index": 0, "function": {"arguments": '"Paris"}'}}]}),
    chat_chunk({}, "tool_calls"),
    'data: {"id":"c1","choices":[],"usage":{"prompt_tokens":10,"completion_tokens":5}}\n\n',
    "data: [DONE]\n\n",
]


SLOW_DOWN = {"error": {"message": "slow down"}}
# what the fake upstream answers to a POST when the next `script` entry is one of these, whatever the path
SCRIPTED_ERRORS: dict[str, tuple[int, Any, dict[str, str]]] = {
    "429": (429, SLOW_DOWN, {"Retry-After": "7", "x-request-id": "req-1"}),
    "429-now": (429, SLOW_DOWN, {"Retry-After": "0"}),
    "429-long": (429, SLOW_DOWN, {"Retry-After": "100"}),
    "402": (402, {"error": {"message": "quota exceeded"}}, {"x-should-retry": "false"}),
    "401": (401, {"error": "token expired"}, {}),
    "404": (404, {"error": "unknown endpoint"}, {}),
    "400": (400, {"error": {"message": "prompt is too long"}}, {}),
    "unsupported": (
        400,
        {
            "error": {
                "message": "The requested model is not supported.",
                "code": "model_not_supported",
                "param": "model",
            }
        },
        {},
    ),
}
# only for a request that carries context_management
CONTEXT_EDIT_ERRORS = {
    "cm-refused": "context_management: Extra inputs are not permitted",
    "no-minimum": 'json: unknown field "clear_at_least"',
    "cm-unsupported": "this model does not support context_management",
}
NATIVE_ANSWER = {
    "id": "msg_1",
    "type": "message",
    "role": "assistant",
    "model": NATIVE,
    "content": [{"type": "text", "text": "ok"}],
    "stop_reason": "end_turn",
    "usage": {"input_tokens": 7, "output_tokens": 1},
}
CHAT_ANSWER = {
    "id": "c1",
    "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 10, "completion_tokens": 1},
}
OTHER_ROUTES: dict[str, tuple[int, Any]] = {
    "/v1/messages/count_tokens": (200, {"input_tokens": 42}),
    "/responses": (200, {"id": "r1", "output": [], "usage": {"input_tokens": 11, "output_tokens": 2}}),
    "/embeddings": (200, {"data": []}),
}


class Upstream(BaseHTTPRequestHandler):
    """The fake Copilot API."""

    protocol_version = "HTTP/1.1"

    def setup(self) -> None:
        super().setup()
        with LOCK:
            STATE["conns"] += 1

    def log_message(self, *a: Any) -> None:
        pass

    def _raw(self, status: int, raw: bytes, headers: Optional[dict[str, str]] = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _json(self, status: int, body: Any, headers: Optional[dict[str, str]] = None) -> None:
        self._raw(status, json.dumps(body).encode(), headers)

    def _sse(self, events: Iterable[str], complete: bool = True) -> None:
        """Chunked, one chunk per event, like the real API. Not complete: the end of the body is missing."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        for e in events:
            raw = e.encode()
            self.wfile.write(b"%x\r\n%s\r\n" % (len(raw), raw))
        if complete:
            self.wfile.write(b"0\r\n\r\n")

    def do_GET(self) -> None:
        if STATE["models_ok"]:
            self._json(200, {"object": "list", "data": STATE["models"]})
        else:
            self._json(503, {"error": "down"})

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        with LOCK:
            STATE["seen"].append((self.path, body, dict(self.headers.items())))
            step = STATE["script"].pop(0) if STATE["script"] else ""
        if step in ("silent-close", "close-header"):  # answer, then close the connection (announced or not)
            self.close_connection = True
        if step in SCRIPTED_ERRORS:
            self._json(*SCRIPTED_ERRORS[step])
        elif step in CONTEXT_EDIT_ERRORS and "context_management" in body:
            self._json(400, {"error": {"message": CONTEXT_EDIT_ERRORS[step]}})
        elif step == "not-json":
            self._raw(200, b"oops")
        elif step == "close-header":
            self._json(200, {"input_tokens": 42}, {"Connection": "close"})
        elif self.path == "/v1/messages":
            self._messages(body, step)
        elif self.path == "/chat/completions":
            self._chat(body, step)
        else:
            self._json(*OTHER_ROUTES.get(self.path, (404, {"error": "unknown endpoint"})))

    def _messages(self, body: dict[str, Any], step: str) -> None:
        if step == "dies-in-an-event":
            self.close_connection = True
            self._sse([NATIVE_SSE[0], NATIVE_SSE[1][:-30]], complete=False)
        elif body.get("stream"):
            self._sse(NATIVE_SSE)
        else:
            self._json(200, NATIVE_ANSWER)

    @staticmethod
    def _slowly(piece: str, count: int) -> Iterator[str]:
        for _ in range(count):
            time.sleep(0.01)
            STATE["pieces"] += 1
            yield piece

    def _chat(self, body: dict[str, Any], step: str) -> None:
        if step == "stream-error":
            self._sse([chat_chunk({"content": "hi"}), 'data: {"error":{"message":"boom"}}\n\n'])
        elif step == "stream-cut":
            self._sse([chat_chunk({"content": "hi"})])
        elif step == "long-tool-call":  # one argument piece every 10 ms, for 5 s or until the proxy hangs up
            piece = chat_chunk({"tool_calls": [{"index": 0, "function": {"arguments": "x"}}]})
            STATE["pieces"] = 0
            with contextlib.suppress(OSError):
                self._sse(itertools.chain([chat_chunk({"content": "hi"})], self._slowly(piece, 500)))
            self.close_connection = True
        elif step == "surrogate-reply":
            self._raw(200, b'{"id":"c1","choices":[{"message":{"content":"x\\ud83d"},"finish_reason":"stop"}]}')
        elif body.get("stream"):
            self._sse(CHAT_SSE)
        else:
            self._json(200, CHAT_ANSWER)


class FakeTokens(cp.TokenManager):
    def __init__(self, base: str):
        super().__init__("gh-test")
        self._base = base
        self.refreshes = 0

    def get_token(self, force_refresh: bool = False, refused: Optional[str] = None) -> tuple[str, str]:
        self.refreshes += bool(force_refresh or refused)
        return "copilot-test", self._base


class BrokenTokens(FakeTokens):
    def get_token(self, force_refresh: bool = False, refused: Optional[str] = None) -> tuple[str, str]:
        raise cp.UpstreamError("GitHub -> Copilot token exchange failed (500)")


def serve(server: Any) -> Any:
    """Run a server in a thread until stop_servers() (the short poll keeps its shutdown fast)."""
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    SERVERS.append(server)
    return server


def stop(server: Any) -> None:
    SERVERS.remove(server)
    server.shutdown()
    server.server_close()


def stop_servers() -> None:
    while SERVERS:
        stop(SERVERS[-1])


def reset_state() -> None:
    """The fake upstream answers normally again and lists its usual models; no kept connections."""
    STATE.update(models_ok=True, models=MODELS, script=[])
    reset_pool()


@contextlib.contextmanager
def captured_log() -> Iterator[io.StringIO]:
    """Everything the proxy logs, debug level included, as text."""
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    level = cp.LOG.level
    cp.LOG.addHandler(handler)
    cp.LOG.setLevel(logging.DEBUG)
    try:
        yield buf
    finally:
        cp.LOG.removeHandler(handler)
        cp.LOG.setLevel(level)


def catalog_for(tm: cp.TokenManager, any_model: bool = True, load: bool = True) -> cp.ModelCatalog:
    catalog = cp.ModelCatalog(tm, any_model=any_model)
    if load:
        catalog.get_models_payload(force=True)
    return catalog


def start_proxy(
    base: str,
    rate: Optional[float] = None,
    any_model: bool = True,
    load: bool = True,
    addr: tuple[str, int] = ("127.0.0.1", 0),
    **kw: Any,
) -> Any:
    tm = FakeTokens(base)
    guard = cp.RequestGuard(rate, False, False)
    return serve(cp.ProxyServer(addr, tm, catalog_for(tm, any_model, load), guard, False, **kw))


def call(
    proxy: Any, method: str, path: str, body: Any = None, headers: Optional[dict[str, str]] = None
) -> tuple[int, dict[str, str], str]:
    """(status, headers, body); status 0 = the proxy dropped the connection without an answer."""
    host = proxy.server_address[0]
    conn = http.client.HTTPConnection(host, proxy.server_address[1], timeout=10)
    try:
        raw = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
        conn.request(method, path, body=raw, headers={"Content-Type": "application/json", **(headers or {})})
        r = conn.getresponse()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read().decode("utf-8", "replace")
    except (http.client.HTTPException, OSError):
        return 0, {}, ""
    finally:
        conn.close()


def raw_call(proxy: Any, request: bytes) -> int:
    """Send raw bytes; the status of the first answer, 0 when there is none."""
    with socket.create_connection(("127.0.0.1", proxy.server_address[1]), timeout=10) as s:
        s.sendall(request)
        try:
            head = s.recv(4096)
        except OSError:
            return 0
    return int(head.split()[1]) if head.startswith(b"HTTP/") else 0


def raw_exchange(proxy: Any, request: bytes, quiet: float = 1.5) -> bytes:
    """Send raw bytes; everything the proxy answers until it closes the connection or stays quiet."""
    out = b""
    with socket.create_connection(("127.0.0.1", proxy.server_address[1]), timeout=quiet) as s:
        s.sendall(request)
        try:
            while True:
                data = s.recv(65536)
                if not data:
                    break
                out += data
        except OSError:
            pass
    return out


def msg(model: str = NATIVE, **extra: Any) -> dict[str, Any]:
    return {"model": model, "max_tokens": 10, "messages": USER, **extra}


def seen_since(mark: int) -> list[tuple[str, dict[str, Any], dict[str, str]]]:
    return STATE["seen"][mark:]


def tool_history(n: int) -> list[dict[str, Any]]:
    """A conversation with n finished tool calls, ending on a tool result."""
    out: list[dict[str, Any]] = list(USER)
    for i in range(n):
        out.append({"role": "assistant", "content": [{"type": "tool_use", "id": f"t{i}", "name": "x", "input": {}}]})
        out.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"t{i}", "content": "r"}]})
    return out


def events(raw: Any) -> list[tuple[str, dict[str, Any]]]:
    """Anthropic SSE text or byte chunks -> [(event name, data)]."""
    text = raw if isinstance(raw, str) else b"".join(raw).decode()
    out = []
    for block in text.split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.split("\n") if ": " in line)
        if "data" in lines:
            out.append((lines.get("event", ""), json.loads(lines["data"])))
    return out


def reset_pool() -> None:
    cp.UPSTREAM.clear()
    STATE["conns"] = 0


class FakeGitHub:
    """Stands in for copilot_proxy.http_json_request: gives the scripted answers in order (the last one again
    after that) and keeps every call as (method, url, headers, payload)."""

    def __init__(self, *answers: tuple[int, dict[str, Any]]):
        self.answers = list(answers)
        self.calls: list[tuple[str, str, dict[str, str], Any]] = []

    def __call__(self, method: str, url: str, headers: Any = None, payload: Any = None) -> tuple[int, dict[str, Any]]:
        self.calls.append((method, url, headers or {}, payload))
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


def copilot_token(token: str = "copilot-1", lifetime: float = 1500, **extra: Any) -> tuple[int, dict[str, Any]]:
    """GitHub's answer to the Copilot token exchange."""
    return 200, {"token": token, "expires_at": time.time() + lifetime, **extra}
