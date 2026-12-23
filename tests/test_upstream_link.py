"""Calls to GitHub and Copilot: the short JSON request, HTTP(S)_PROXY, the CONNECT tunnel, the connection pool."""

from __future__ import annotations

import base64
import contextlib
import http.client
import logging
import socket
import socketserver
import threading
from typing import Any

import pytest

import copilot_proxy as cp
from tests.helpers import DEAD, STATE, Upstream, serve

BASIC = "Basic " + base64.b64encode(b"user:p@ss").decode()


class Recorder(socketserver.ThreadingTCPServer):
    """A TCP server that keeps the request of every connection, answers with `reply` and closes."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, reply: bytes = b""):
        self.reply, self.received = reply, []
        super().__init__(("127.0.0.1", 0), RecorderHandler)

    @property
    def port(self) -> int:
        return self.server_address[1]


class RecorderHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        self.server.received.append(self.read_request())
        if self.server.reply:
            self.request.sendall(self.server.reply)

    def read_request(self) -> bytes:
        """The whole request: head and Content-Length body. http.client sends the two separately, and closing
        with the body unread would reset the connection instead of ending it."""
        data = b""
        while b"\r\n\r\n" not in data:
            data += self.request.recv(65536)
        head, _, body = data.partition(b"\r\n\r\n")
        lengths = [line.split(b":")[1] for line in head.split(b"\r\n") if line.lower().startswith(b"content-length:")]
        while len(body) < int(lengths[0] if lengths else 0):
            body += self.request.recv(65536)
        return head + b"\r\n\r\n" + body


def test_json_request_answers(base: str) -> None:
    status, body = cp.http_json_request("GET", f"{base}/models", {"X-Test": "1"})
    assert (status, body["object"], len(body["data"])) == (200, "list", 2)
    STATE["models_ok"] = False
    assert cp.http_json_request("GET", f"{base}/models") == (503, {"error": "down"})  # an HTTP error is an answer
    STATE["script"] = ["not-json"]
    assert cp.http_json_request("POST", f"{base}/x", payload={"a": "é"}) == (200, {"error": "oops"})
    path, sent, headers = STATE["seen"][-1]
    assert (path, sent, headers["Content-Type"], headers["Accept"]) == (
        "/x",
        {"a": "é"},
        "application/json",
        "application/json",
    )


def test_json_request_never_raises_on_a_network_error() -> None:
    status, body = cp.http_json_request("GET", f"{DEAD}/models", timeout=5)
    assert status == 0
    assert "refused" in body["error"].lower()
    empty = serve(Recorder(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n[]"))
    assert cp.http_json_request("GET", f"http://127.0.0.1:{empty.port}/") == (200, {"error": "[]"})
    hangs_up = serve(Recorder())
    status, body = cp.http_json_request("GET", f"http://127.0.0.1:{hangs_up.port}/")
    assert (status, "error" in body) == (0, True)


def test_error_text_of_a_copilot_answer() -> None:
    assert cp.upstream_error(b'{"error":{"message":"too long","code":"context_length"}}') == (
        "too long",
        "context_length",
    )
    assert cp.upstream_error(b'{"error":{"message":"no code"}}') == ("no code", "")
    assert cp.upstream_error(b" 502 Bad Gateway\n") == ("502 Bad Gateway", "")
    assert cp.upstream_error(b'{"error":"plain"}') == ('{"error":"plain"}', "")


def test_proxy_setting_forms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_PROXY", "")
    assert cp.upstream_proxy("https", "api.example") is None  # no proxy set
    assert cp.upstream_proxy("https", "") is None
    monkeypatch.setenv("HTTPS_PROXY", "proxy.local:3128")  # without a scheme
    assert cp.upstream_proxy("https", "api.example") == ("proxy.local", 3128, {})
    monkeypatch.setenv("HTTPS_PROXY", "user:p%40ss@[::1]:3128")  # without a scheme: credentials and IPv6 still parse
    assert cp.upstream_proxy("https", "api.example") == (
        "::1",
        3128,
        {"Proxy-Authorization": "Basic " + base64.b64encode(b"user:p@ss").decode()},
    )
    monkeypatch.setenv("HTTPS_PROXY", "//")  # no host at all
    with pytest.raises(OSError, match="Unsupported http:// proxy for https"):
        cp.upstream_proxy("https", "api.example")
    monkeypatch.setenv("HTTPS_PROXY", "http://user@proxy.local")  # default port, user without a password
    assert cp.upstream_proxy("https", "api.example") == (
        "proxy.local",
        8080,
        {"Proxy-Authorization": "Basic " + base64.b64encode(b"user:").decode()},
    )
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.local:99999999")
    with pytest.raises(OSError, match="Invalid port in https proxy setting"):
        cp.upstream_proxy("https", "api.example")
    monkeypatch.delenv("HTTPS_PROXY")
    monkeypatch.setenv("ALL_PROXY", "http://all.local:1")
    assert cp.upstream_proxy("https", "api.example") == ("all.local", 1, {})


def test_plain_http_goes_through_the_proxy_with_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    proxy = serve(cp.ThreadingHTTPServer(("127.0.0.1", 0), Upstream))  # the fake upstream plays the HTTP proxy
    monkeypatch.setenv("HTTP_PROXY", f"http://user:p%40ss@127.0.0.1:{proxy.server_address[1]}")
    monkeypatch.setenv("NO_PROXY", "")
    up = cp.UPSTREAM.post("http://copilot.test/api", "/chat/completions", {"Content-Type": "application/json"}, b"{}")
    assert (up.status, up.body()) == (404, b'{"error": "unknown endpoint"}')  # the fake has no such path
    path, _, headers = STATE["seen"][-1]
    assert (path, headers["Proxy-Authorization"], headers["Host"]) == (
        "http://copilot.test/api/chat/completions",
        BASIC,
        "copilot.test",
    )


def test_https_asks_the_proxy_for_a_tunnel(monkeypatch: pytest.MonkeyPatch) -> None:
    refusing = serve(Recorder(b"HTTP/1.1 403 Forbidden\r\n\r\n"))
    monkeypatch.setenv("HTTPS_PROXY", f"http://user:p%40ss@127.0.0.1:{refusing.port}")
    monkeypatch.setenv("NO_PROXY", "")
    with pytest.raises(OSError, match="Tunnel connection failed: 403"):
        cp.UPSTREAM.post("https://copilot.test", "/v1/messages", {}, b"{}")
    request = refusing.received[0].decode().split("\r\n")
    assert request[0].startswith("CONNECT copilot.test:443 HTTP/1.")
    assert f"Proxy-Authorization: {BASIC}" in request
    assert b"/v1/messages" not in refusing.received[0]  # nothing of the request before the tunnel stands

    monkeypatch.setenv("NO_PROXY", "127.0.0.1")  # bypassed: the proxy is not asked
    with pytest.raises(ConnectionRefusedError):
        cp._connect("https://127.0.0.1:1")
    assert len(refusing.received) == 1


def test_an_answerless_new_connection_is_an_error_not_a_retry() -> None:
    hangs_up = serve(Recorder())
    with pytest.raises(http.client.RemoteDisconnected):
        cp.UPSTREAM.post(f"http://127.0.0.1:{hangs_up.port}", "/v1/messages", {}, b"{}")
    assert [r.split(b"\r\n")[0] + r[-2:] for r in hangs_up.received] == [b"POST /v1/messages HTTP/1.1{}"]  # sent once


class FakeConnection:
    def __init__(self) -> None:
        self.sock: Any = None
        self.closed = False

    def close(self) -> None:
        self.closed = True


def test_pool_keeps_the_newest_idle_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cp, "POOL_MAX_IDLE", 2)
    pool = cp.UpstreamPool()
    conns = [FakeConnection() for _ in range(3)]
    for conn in conns:
        pool.give("https://api.test", cp._Link(conn, "", {}))
    assert [c.closed for c in conns] == [True, False, False]
    assert pool._take("https://api.test") is None  # both are closed on the other side (no socket): dropped
    assert [c.closed for c in conns] == [True, True, True]
    assert pool._take("https://other.test") is None


def test_idle_connection_is_not_reused_after_the_idle_limit(base: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def post() -> int:
        up = cp.UPSTREAM.post(base, "/embeddings", {"Content-Type": "application/json"}, b"{}")
        up.body()
        return up.status

    STATE["conns"] = 0
    assert (post(), post(), STATE["conns"]) == (200, 200, 1)
    monkeypatch.setattr(cp, "POOL_IDLE_SECONDS", 0.0)
    assert (post(), STATE["conns"]) == (200, 2)


def test_looks_open_notices_a_closed_peer() -> None:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    conn = http.client.HTTPConnection("127.0.0.1", listener.getsockname()[1], timeout=5)
    assert cp._looks_open(conn) is False  # not connected yet
    conn.connect()
    peer, _ = listener.accept()
    assert cp._looks_open(conn) is True
    peer.close()
    listener.close()
    threading.Event().wait(0.05)  # the FIN arrives
    assert cp._looks_open(conn) is False
    conn.sock.close()
    assert cp._looks_open(conn) is False  # a closed socket of our own


def test_response_closed_before_its_end_is_not_reused(base: str) -> None:
    STATE["conns"] = 0
    up = cp.UPSTREAM.post(base, "/v1/messages", {"Content-Type": "application/json"}, b'{"stream":true}')
    assert next(up.lines()).startswith(b"event: message_start")
    assert up.header("Content-Type") == "text/event-stream"
    assert up.header("X-Missing", "none") == "none"
    up.close()
    up.close()  # a second close does nothing
    again = cp.UPSTREAM.post(base, "/embeddings", {"Content-Type": "application/json"}, b"{}")
    assert (again.body(), again.body(), STATE["conns"]) == (b'{"data": []}', b'{"data": []}', 2)


def test_log_lines_are_made_printable() -> None:
    log_filter = cp._PrintableLog()
    record = logging.LogRecord("copilot-proxy", logging.INFO, __file__, 1, "%d models\x1b[2J", ("many",), None)
    assert log_filter.filter(record) is True  # arguments that do not fit the message: the message alone is kept
    assert (record.msg, record.args) == ("%d models\\x1b[2J", ())
    assert cp.printable("a\rb\u202ec\nd") == "a\\x0db\\u202ec\\x0ad"
    assert cp.printable("\u061c\u200e\u200f") == "\\u061c\\u200e\\u200f"


def test_a_redirect_does_not_take_the_login_along() -> None:
    other = serve(Recorder(b"HTTP/1.1 200 OK\r\nContent-Length: 13\r\n\r\n{\"token\":\"x\"}"))
    location = f"Location: http://localhost:{other.port}/".encode()
    github = serve(Recorder(b"HTTP/1.1 302 Found\r\nContent-Length: 0\r\n" + location + b"\r\n\r\n"))
    status, _ = cp.http_json_request("GET", f"http://127.0.0.1:{github.port}/", {"Authorization": "token gho_x"})
    assert (status, other.received) == (302, [])


def test_all_proxy_covers_the_calls_to_github(monkeypatch: pytest.MonkeyPatch) -> None:
    # the calls to Copilot already went through ALL_PROXY, or were refused for a proxy type the proxy cannot use
    proxy = serve(Recorder(b"HTTP/1.1 200 OK\r\nContent-Length: 8\r\n\r\n{\"a\": 1}"))
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ALL_PROXY", f"http://127.0.0.1:{proxy.port}")
    assert cp.http_json_request("GET", "http://github.invalid/x") == (200, {"a": 1})
    assert proxy.received[0].startswith(b"GET http://github.invalid/x")
    monkeypatch.setenv("ALL_PROXY", "socks5://127.0.0.1:1080")
    status, body = cp.http_json_request("GET", "http://github.invalid/x")
    assert (status, "Unsupported socks5:// proxy" in body["error"]) == (0, True)
    monkeypatch.setenv("ALL_PROXY", "http://user:p[ss@127.0.0.1:3128")  # a "[" that is not escaped
    status, body = cp.http_json_request("GET", "http://github.invalid/x")
    assert (status, body["error"]) == (0, "OSError: Unreadable http proxy setting")


def test_an_answer_sent_before_the_whole_body_was_read_is_passed_on(monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(Recorder(b"HTTP/1.1 413 Too Large\r\nContent-Length: 9\r\n\r\ntoo large"))
    send = http.client.HTTPConnection.send

    def hung_up_during_the_body(self: http.client.HTTPConnection, data: Any) -> None:
        send(self, data)
        if data == b"{}":
            raise BrokenPipeError(32, "Broken pipe")

    monkeypatch.setattr(http.client.HTTPConnection, "send", hung_up_during_the_body)
    pool = cp.UpstreamPool()
    up = pool.post(f"http://127.0.0.1:{server.port}", "/v1/messages", {}, b"{}")
    assert (up.status, up.body(), len(server.received), pool._idle) == (413, b"too large", 1, {})


def test_answer_with_connection_close_is_hung_up_on_when_it_is_no_longer_read() -> None:
    hung_up = threading.Event()

    class Streaming(RecorderHandler):
        def handle(self) -> None:
            super().handle()
            self.request.settimeout(5)
            with contextlib.suppress(OSError):
                if not self.request.recv(1):
                    hung_up.set()

    server = Recorder(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\ndata: 1\n\n")
    server.RequestHandlerClass = Streaming
    serve(server)
    up = cp.UpstreamPool().post(f"http://127.0.0.1:{server.port}", "/v1/messages", {}, b"{}")
    assert next(up.lines()) == b"data: 1\n"
    up.close()
    assert hung_up.wait(2), "Copilot goes on writing an answer nobody reads"
