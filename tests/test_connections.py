"""Rate limit, manual approval, upstream connection reuse, IPv6 and Unix-socket listeners."""

from __future__ import annotations

import builtins
import http.client
import json
import socket
import stat
import threading
import time
from pathlib import Path
from typing import Any

import pytest

import copilot_proxy as cp
from tests import helpers
from tests.helpers import (
    CHAT,
    NATIVE,
    NATIVE_SSE,
    STATE,
    USER,
    FakeTokens,
    call,
    catalog_for,
    msg,
    reset_pool,
    seen_since,
    serve,
    start_proxy,
    stop,
)

needs_unix_sockets = pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="no Unix sockets on this platform")


def test_rate_limit(base: str) -> None:
    r = start_proxy(base, rate=30.0)
    first = call(r, "POST", "/v1/messages", msg())[0]
    s, h, _ = call(r, "POST", "/v1/messages", msg())
    assert (first, s, h.get("retry-after", "").isdigit()) == (200, 429, True), "R1 rate limit 429 + Retry-After"
    assert call(r, "POST", "/v1/embeddings", {"input": "x"})[0] == 429, "R2 rate limit covers /v1/embeddings"


def test_manual_approval(proxy: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    proxy.guard.manual_approval = True
    answers = ["n", "y"]
    monkeypatch.setattr(builtins, "input", lambda prompt="": answers.pop(0))
    assert (call(proxy, "POST", "/v1/messages", msg())[0], call(proxy, "POST", "/v1/messages", msg())[0]) == (
        403,
        200,
    ), "R3 --manual: refused = 403, approved = 200"


def test_requests_share_one_upstream_connection(proxy: Any) -> None:
    reset_pool()  # the proxy fixture's model list request does not count
    codes = [
        call(proxy, "POST", "/v1/messages", msg())[0],
        call(proxy, "POST", "/v1/messages", msg(stream=True))[0],
        call(proxy, "POST", "/v1/messages", msg(CHAT, stream=True))[0],
        call(proxy, "POST", "/v1/messages/count_tokens", {"model": NATIVE, "messages": USER})[0],
        call(proxy, "POST", "/v1/chat/completions", {"model": CHAT, "messages": USER, "stream": True})[0],
    ]
    assert (codes, STATE["conns"]) == ([200] * 5, 1), "K1 five requests in a row use one upstream connection"


def test_kept_connection_closed_by_copilot(proxy: Any) -> None:
    STATE["script"] = ["silent-close"]
    a = call(proxy, "POST", "/v1/messages", msg())[0]
    time.sleep(0.1)  # the fake upstream has closed the kept connection by now
    assert (a, call(proxy, "POST", "/v1/messages", msg())[0]) == (200, 200), (
        "K2 Copilot closed the kept connection: the next request still works"
    )


def test_closed_connection_noticed_while_sending(proxy: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cp, "_looks_open", lambda conn: True)  # the close goes unnoticed until the request is sent
    STATE["script"], mark = ["silent-close"], len(STATE["seen"])
    a = call(proxy, "POST", "/v1/messages", msg())[0]
    time.sleep(0.1)
    assert (a, call(proxy, "POST", "/v1/messages", msg())[0], len(seen_since(mark))) == (200, 200, 2), (
        "K3 closed connection noticed only while sending: one retry on a new connection"
    )


def test_connection_close_header_from_copilot(proxy: Any) -> None:
    reset_pool()
    STATE["script"] = ["close-header"]
    a = call(proxy, "POST", "/v1/messages/count_tokens", {"model": NATIVE, "messages": USER})[0]
    assert (a, call(proxy, "POST", "/v1/messages", msg())[0], STATE["conns"]) == (200, 200, 2), (
        "K4 'Connection: close' from Copilot: that connection is not reused"
    )


def test_parallel_requests(proxy: Any) -> None:
    reset_pool()
    codes = []

    def worker() -> None:
        for _ in range(4):
            codes.append(call(proxy, "POST", "/v1/messages", msg(stream=True))[0])

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert (codes.count(200), STATE["conns"] <= 6) == (24, True), (
        "K5 24 requests from 6 threads: all answered, at most 6 upstream connections"
    )


def test_listens_on_ipv6(base: str) -> None:
    if not socket.has_ipv6:
        pytest.skip("no IPv6 on this machine")
    try:
        six = start_proxy(base, addr=("::1", 0))
    except OSError as exc:  # IPv6 compiled in, but no ::1 address here (some containers)
        pytest.skip(f"cannot bind ::1: {exc}")
    assert call(six, "GET", "/health")[0] == 200, "S1 listens on IPv6 (-H ::1)"


@needs_unix_sockets
def test_unix_socket_listener(base: str, short_tmp: Path) -> None:
    path = short_tmp / "run" / "p.sock"
    tm = FakeTokens(base)
    srv = serve(cp.UnixProxyServer(str(path), tm, catalog_for(tm), cp.RequestGuard(None, False, False), False))

    class UnixConnection(http.client.HTTPConnection):
        def connect(self) -> None:
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.connect(str(path))

    conn = UnixConnection("localhost", timeout=10)
    body = json.dumps(msg(stream=True)).encode()
    conn.request("POST", "/v1/messages", body=body, headers={"Content-Type": "application/json"})
    r = conn.getresponse()
    answer = r.read().decode()
    conn.request("GET", "/health")  # same connection again
    again = conn.getresponse()
    again.read()
    conn.close()
    mode = stat.S_IMODE(path.stat().st_mode)
    stop(srv)
    assert (r.status, answer, again.status, mode, path.exists()) == (200, "".join(NATIVE_SSE), 200, 0o600, False), (
        "S2 Unix socket: stream, second request on the same connection, mode 0600, file removed at stop"
    )


def test_rate_limit_can_wait_instead_of_refusing(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []
    monkeypatch.setattr(cp.time, "sleep", waits.append)
    guard = cp.RequestGuard(30.0, True, False)
    assert [guard.check("POST /v1/messages"), guard.check("POST /v1/messages")] == [(True, None), (True, None)]
    assert len(waits) == 1
    assert 29 < waits[0] <= 30


def test_manual_approval_without_a_terminal_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_terminal(_prompt: str = "") -> str:
        raise EOFError

    monkeypatch.setattr(builtins, "input", no_terminal)
    assert cp.RequestGuard(None, False, True).check("POST /v1/messages") == (False, None)


def unix_server(path: Path, base: str) -> Any:
    tm = FakeTokens(base)
    return cp.UnixProxyServer(str(path), tm, catalog_for(tm, load=False), cp.RequestGuard(None, False, False), False)


@needs_unix_sockets
def test_unix_socket_left_by_an_earlier_run_is_replaced(base: str, short_tmp: Path) -> None:
    path = short_tmp / "p.sock"
    stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stale.bind(str(path))
    stale.close()  # the file stays, nobody listens
    srv = serve(unix_server(path, base))
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    stop(srv)
    assert not path.exists()


@needs_unix_sockets
def test_unix_socket_in_use_or_not_a_socket_is_left_alone(base: str, short_tmp: Path) -> None:
    path = short_tmp / "p.sock"
    first = serve(unix_server(path, base))
    with pytest.raises(SystemExit, match="Another proxy is already listening"):
        unix_server(path, base)
    assert path.exists()  # the running proxy keeps its socket
    stop(first)
    path.write_text("a file of the user")
    with pytest.raises(SystemExit, match="exists and is not a socket; refusing to replace it"):
        unix_server(path, base)
    assert path.read_text() == "a file of the user"


def test_request_whose_client_left_the_queue_is_not_sent(base: str) -> None:
    p = start_proxy(base)
    p.guard = cp.RequestGuard(0.4, wait_on_limit=True, manual_approval=False)
    mark = len(STATE["seen"])
    assert call(p, "POST", "/v1/messages", msg())[0] == 200
    body = json.dumps(msg()).encode()
    head = b"POST /v1/messages HTTP/1.1\r\nHost: localhost\r\nContent-Length: %d\r\n\r\n" % len(body)
    with socket.create_connection(p.server_address, timeout=10) as s:  # has to wait, and leaves
        s.sendall(head + body)
        time.sleep(0.1)
    assert call(p, "POST", "/v1/messages", msg())[0] == 200  # waits its turn behind that one
    assert len(seen_since(mark)) == 2, "Copilot got a prompt nobody waits for any more"


def test_slow_reader_gets_a_whole_answer_and_a_stopped_one_no_second_answer(
    base: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    size = 24 * 2**20
    monkeypatch.setitem(helpers.OTHER_ROUTES, "/embeddings", (200, {"data": "y" * size}))
    monkeypatch.setattr(cp.Handler, "timeout", 0.5)
    p = start_proxy(base)

    def read(pause: float, stop_for: float) -> bytes:
        got = bytearray()
        with socket.create_connection(p.server_address, timeout=5) as s:
            s.sendall(b"POST /v1/embeddings HTTP/1.1\r\nHost: localhost\r\nContent-Length: 2\r\n\r\n{}")
            got += s.recv(65536)
            time.sleep(stop_for)
            while len(got) < size:
                data = s.recv(262144)
                if not data:
                    break
                got += data
                time.sleep(pause)
        return bytes(got)

    steady = read(pause=0.01, stop_for=0)  # takes about a second, twice the timeout, but is never silent
    stopped = read(pause=0, stop_for=1)
    assert (len(steady) >= size, steady.count(b"HTTP/1.1 ")) == (True, 1)
    assert (len(stopped) < size, stopped.count(b"HTTP/1.1 ")) == (True, 1), "an error written into the answer"
