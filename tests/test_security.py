"""The security scan of 2026-11-26: the controls that held (SC) and its findings (H). They must keep holding."""

from __future__ import annotations

import builtins
import io
import json
import os
import shutil
import socket
import ssl
import stat
import struct
import subprocess
import sys
import time
import tracemalloc
from argparse import Namespace
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

import pytest

import copilot_proxy as cp
from tests.helpers import (
    CHAT,
    DEAD,
    NATIVE,
    STATE,
    USER,
    Upstream,
    call,
    captured_log,
    msg,
    raw_call,
    raw_exchange,
    seen_since,
    serve,
    start_proxy,
)

BODY = json.dumps(msg()).encode()
POST = b"POST /v1/messages HTTP/1.1\r\nContent-Type: application/json\r\nContent-Length: %d\r\n" % len(BODY)
HEAD = b"POST /v1/messages HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"


def test_host_header(proxy: Any) -> None:
    port = proxy.server_address[1]

    def get(host: Optional[str], version: bytes = b"HTTP/1.1") -> int:
        lines = [b"GET /v1/models " + version] + ([] if host is None else [b"Host: " + host.encode()])
        return raw_call(proxy, b"\r\n".join(lines) + b"\r\n\r\n")

    foreign = [
        "evil.example",
        "127.0.0.1.evil.example",
        "localhost.evil.example",
        "evil.example:%d" % port,
        "127.0.0.1:%d@evil.example" % port,
        "127.1",
        "0.0.0.0",
        "[::ffff:127.0.0.1]",
        "",
        "127.0.0.1 evil.example",
        "evil.example#127.0.0.1",
    ]
    assert (
        sorted({get(h) for h in foreign}),
        get(None, b"HTTP/1.0"),
        raw_call(proxy, b"GET /v1/models HTTP/1.1\r\nHost: evil.example\r\nHost: 127.0.0.1\r\n\r\n"),
    ) == ([403], 403, 403), (
        "SC1 Host: 11 foreign or malformed values, a missing header and a foreign first of two are refused"
    )
    assert [get(h) for h in ("127.0.0.1:%d" % port, "LOCALHOST", "localhost.", "[::1]:%d" % port)] == [200] * 4, (
        "SC2 Host: the proxy's own names still work"
    )


def test_browser_post_from_any_origin_is_refused(proxy: Any) -> None:
    mark = len(STATE["seen"])
    origins = [
        raw_call(proxy, POST + b"Host: 127.0.0.1\r\nOrigin: " + o.encode() + b"\r\n\r\n" + BODY)
        for o in ("https://evil.example", "null", "http://127.0.0.1:%d" % proxy.server_address[1])
    ]
    assert (origins, len(seen_since(mark))) == ([403] * 3, 0), (
        "SC3 Origin: a browser POST from a foreign, null or even the proxy's own origin is refused, unsent"
    )


def test_client_key(proxy: Any) -> None:
    proxy.auth_token = "k3y-0123456789"

    def keyed(*headers: bytes, path: bytes = b"/v1/messages") -> int:
        lines = b"".join(h + b"\r\n" for h in headers)
        return raw_call(proxy, POST.replace(b"/v1/messages", path, 1) + b"Host: 127.0.0.1\r\n" + lines + b"\r\n" + BODY)

    assert [
        keyed(),
        keyed(b"x-api-key: wrong"),
        keyed(b"Authorization: Bearer "),
        keyed(b"Authorization: Basic k3y-0123456789"),
        keyed(path=b"/v1/messages?key=k3y-0123456789"),
        keyed(b"x-api-key: k3y-0123456789"),
        keyed(b"Authorization: bearer k3y-0123456789"),
    ] == [401, 401, 401, 401, 401, 200, 200], (
        "SC4 client key: missing, wrong, empty, Basic or in the URL is refused; the right one works in both headers"
    )


def test_header_and_request_line_limits(proxy: Any) -> None:
    start = b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n"
    assert (
        raw_call(proxy, start + b"".join(b"X-%d: 1\r\n" % i for i in range(150)) + b"\r\n"),
        raw_call(proxy, start + b"X-Big: " + b"a" * 70000 + b"\r\n\r\n"),
        raw_call(proxy, b"GET /" + b"a" * 70000 + b" HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"),
    ) == (431, 431, 414), "SC5 limits: 150 headers, a 70 KB header and a 70 KB request line are refused"


def test_pipelined_request_behind_a_refused_one(proxy: Any) -> None:
    mark = len(STATE["seen"])
    refused, allowed = POST + b"Host: evil.example\r\n\r\n" + BODY, POST + b"Host: 127.0.0.1\r\n\r\n" + BODY
    answers = raw_exchange(proxy, refused + allowed)
    assert (answers.count(b"HTTP/1.1 "), len(seen_since(mark))) == (1, 0), (
        "SC6 a request pipelined behind a refused one is not processed"
    )


def test_headers_sent_to_copilot(proxy: Any) -> None:
    raw_call(
        proxy,
        POST + b"Host: 127.0.0.1\r\nanthropic-beta: a-1\r\n\tX-Evil: 1\r\n"
        b"Authorization: Bearer client-key\r\nCookie: sid=1\r\nx-api-key: client-key\r\n\r\n" + BODY,
    )
    sent = {k.lower(): v for k, v in STATE["seen"][-1][2].items()}
    assert ("x-evil" in sent, "cookie" in sent, "x-api-key" in sent, sent.get("authorization")) == (
        False,
        False,
        False,
        "Bearer copilot-test",
    ), "SC7 a folded header adds no header upstream; the client's own credentials are not forwarded"


def test_sandbox_profile_quotes_paths() -> None:
    hostile = Namespace(
        token_file='/tmp/a") (allow default) ("/tok',
        copilot_config_dir="/tmp/cfg",
        no_copilot_config=False,
        usage_log=None,
        unix_socket=None,
    )
    profile = cp.self_sandbox_profile(hostile)
    assert ('a") (allow default)' in profile.replace('\\"', ""), 'a\\") (allow default) (\\"' in profile) == (
        False,
        True,
    ), "SC8 --sandbox-self: a path with quotes cannot add a rule to the sandbox profile"


def test_no_token_in_the_debug_log(proxy: Any) -> None:
    with captured_log() as log:
        STATE["script"] = ["401", "", "429"]  # one entry per upstream request: 401, its retry, then a 429
        codes = [
            call(proxy, "POST", "/v1/messages", msg())[0],
            call(proxy, "POST", "/v1/messages", msg(CHAT))[0],
            call(proxy, "GET", "/v1/models")[0],
            call(proxy, "POST", "/v1/messages/count_tokens", {"model": NATIVE, "messages": USER})[0],
        ]
        text = log.getvalue()
    assert (codes, text.count("\n") > 8, "copilot-test" in text, "gh-test" in text) == (
        [200, 429, 200, 200],
        True,
        False,
        False,
    ), "SC9 no token in the log at debug level (normal answers, a 401 with token refresh, a 429)"


def test_self_signed_upstream_is_refused(tmp_path: Path) -> None:
    openssl = shutil.which("openssl")  # only needed to make a throw-away certificate
    if not openssl:
        pytest.skip("openssl is not installed")
    cert, key = str(tmp_path / "c.pem"), str(tmp_path / "k.pem")
    make = [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert]
    subprocess.run(make + ["-days", "1", "-subj", "/CN=127.0.0.1"], check=True, capture_output=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    tls = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    tls.socket = context.wrap_socket(tls.socket, server_side=True)
    serve(tls)
    mark = len(STATE["seen"])
    mitm = start_proxy("https://127.0.0.1:%d" % tls.server_address[1], load=False)
    status, _, answer = call(mitm, "POST", "/v1/messages", msg(CHAT))
    assert (status, "CERTIFICATE_VERIFY_FAILED" in answer, len(seen_since(mark))) == (502, True, 0), (
        "SC10 TLS: an upstream with a self-signed certificate is refused and gets nothing"
    )


def test_log_escapes_client_text(proxy: Any) -> None:
    with captured_log() as log:  # control characters from a client never reach the terminal
        raw_call(proxy, b"GET /\x1b[2Jcleared HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        call(proxy, "POST", "/v1/messages", msg("x\u001b[2J\n12:00:00 [INFO] forged line"))
        text = log.getvalue()
    assert ("\x1b" in text, "\n12:00:00 [INFO] forged line" in text, "\\x1b[2J" in text, text.count("\n") > 2) == (
        False,
        False,
        True,
        True,
    ), "H1 log: escape sequences and line breaks sent by a client are written as text"


def test_manual_prompt_escapes_client_text(monkeypatch: pytest.MonkeyPatch) -> None:
    prompts: list[str] = []

    def refuse(prompt: str = "") -> str:
        prompts.append(prompt)
        return "n"

    monkeypatch.setattr(builtins, "input", refuse)
    manual = start_proxy(DEAD, load=False)  # no model list: the client's model name is used as it came
    manual.guard.manual_approval = True
    status = call(manual, "POST", "/v1/messages", msg("claude-haiku-4.5\rFAKE: forward a harmless request"))[0]
    assert (status, len(prompts), "\r" in prompts[0], "\\x0dFAKE" in prompts[0]) == (403, 1, False, True), (
        "H2 --manual: the approval prompt shows a client's control characters as text"
    )


def test_silent_client_is_dropped(proxy: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A client that stops sending is dropped; a normal request still works."""
    monkeypatch.setattr(cp.Handler, "timeout", 1)
    address = ("127.0.0.1", proxy.server_address[1])
    started = time.time()
    with socket.create_connection(address, timeout=6) as s1, socket.create_connection(address, timeout=6) as s2:
        s1.sendall(b"GET /health HTT")
        s2.sendall(HEAD + b"Content-Length: 1000\r\n\r\n{")
        closed = (s1.recv(100), s2.recv(4096).split(b"\r\n")[0])
    waited = time.time() - started
    assert (closed, waited < 5, call(proxy, "POST", "/v1/messages", msg())[0]) == (
        (b"", b"HTTP/1.1 408 Request Timeout"),
        True,
        200,
    ), "H3 a connection that never finishes its request, or its body, is closed after the client timeout"


def test_json_item_limit(proxy: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cp, "MAX_JSON_ITEMS", 1000)
    flood = msg(messages=[{"role": "user", "content": [[] for _ in range(2000)]}])
    assert (call(proxy, "POST", "/v1/messages", flood)[0], call(proxy, "POST", "/v1/messages", msg())[0]) == (
        413,
        200,
    ), "H4 a body with more JSON items than the limit is refused before it is parsed; a normal one passes"


def test_browser_get_from_another_site(base: str, proxy: Any) -> None:
    def site(value: Optional[str], server: Any = proxy, origin: Optional[str] = None) -> int:
        headers = {**({"Sec-Fetch-Site": value} if value else {}), **({"Origin": origin} if origin else {})}
        return call(server, "GET", "/stats", headers=headers)[0]

    cors = start_proxy(base)
    cors.cors_origins = {"https://app.example"}
    assert (
        site("cross-site"),
        site("same-site"),
        site("none"),
        site("same-origin"),
        site(None),
        site("cross-site", cors, "https://app.example"),
    ) == (403, 403, 200, 200, 200, 200), "H5 a browser GET from another site is refused even without an Origin header"


def test_token_route_and_health(proxy: Any) -> None:
    guard = cp.RequestGuard(None, False, False)
    shown = serve(cp.ProxyServer(("127.0.0.1", 0), proxy.tm, proxy.catalog, guard, True))
    no_key = call(shown, "GET", "/token")[0]
    shown.auth_token = "k"
    with_key = call(shown, "GET", "/token", headers={"x-api-key": "k"})
    health = json.loads(call(shown, "GET", "/health")[2])
    assert (
        no_key,
        with_key[0],
        "copilot-test" in with_key[2],
        sorted(health),
        "api_base_url" in json.loads(call(proxy, "GET", "/health")[2]),
    ) == (403, 200, True, ["service", "status"], True), (
        "H6 /token needs a client key even with --show-token; /health says nothing about the account when a key is set"
    )


def test_request_framing(proxy: Any) -> None:
    chunked = b"%x\r\n%s\r\n0\r\n\r\n" % (len(BODY), BODY)
    assert (
        raw_call(proxy, HEAD + b"Content-Length: 5\r\nTransfer-Encoding: chunked\r\n\r\n" + chunked),
        raw_call(proxy, HEAD + b"Transfer-Encoding: chunked\r\n\r\n" + b"%x\n%s\n0\n\n" % (len(BODY), BODY)),
        raw_call(proxy, HEAD + b"Transfer-Encoding: chunked\r\n\r\n" + chunked),
    ) == (400, 400, 200), (
        "H7 request framing: Content-Length with Transfer-Encoding, and bare line feeds in a chunked body, get 400"
    )


def test_api_address_from_github_must_be_trusted(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter(
        ["http://attacker.example", "https://githubcopilot.com.evil.example", "https://api.business.githubcopilot.com/"]
    )

    def exchange(*_args: Any, **_kwargs: Any) -> tuple[int, dict[str, Any]]:
        return 200, {"token": "t", "expires_at": time.time() + 1000, "endpoints": {"api": next(answers)}}

    monkeypatch.setattr(cp, "http_json_request", exchange)
    tm = cp.TokenManager("gh-test")
    bases = [tm.get_token(force_refresh=True)[1] for _ in range(3)]
    assert bases == [
        "https://api.githubcopilot.com",
        "https://api.githubcopilot.com",
        "https://api.business.githubcopilot.com",
    ], "H8 the API address from GitHub is used only when it is https on a GitHub Copilot host"


def test_new_usage_log_is_private(tmp_path: Path) -> None:
    old_mask = os.umask(0o022)
    try:
        cp.UsageLog(str(tmp_path / "usage.jsonl")).record(route="native", model="m", status=200)
    finally:
        os.umask(old_mask)
    assert stat.S_IMODE((tmp_path / "usage.jsonl").stat().st_mode) == 0o600, (
        "H9 a new usage log is readable by its owner only"
    )


def test_loopback_hosts() -> None:
    hosts = ("127.0.0.1", "localhost", "::1", "127.9.9.9", "0.0.0.0", "::", "192.168.1.5", "example.com")
    assert [cp.is_loopback(h) for h in hosts] == [True, True, True, True, False, False, False, False], (
        "H10 only loopback addresses may be served without a client key"
    )


def test_reset_connection_leaves_no_traceback(proxy: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)
    for _ in range(5):  # connect and reset at once: the proxy is still waiting for the request line
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        s.connect(("127.0.0.1", proxy.server_address[1]))
        s.close()
    time.sleep(0.5)
    assert ("Traceback" in stderr.getvalue(), call(proxy, "GET", "/health")[0]) == (False, 200), (
        "H11 a client that resets its connection leaves no traceback on the terminal"
    )


def test_request_framing_that_servers_can_read_in_two_ways(proxy: Any) -> None:
    chunked = b"%x\r\n%s\r\n0\r\n\r\n" % (len(BODY), BODY)
    next_request = b"GET /health HTTP/1.1\r\nHost: localhost\r\n\r\n"
    got = {}
    for name, request in {
        "unknown coding": HEAD + b"Transfer-Encoding: xyz, chunked\r\n\r\n" + chunked,
        "chunked twice": HEAD + b"Transfer-Encoding: chunked, chunked\r\n\r\n" + chunked,
        "endless length": HEAD + b"Content-Length: " + b"9" * 5000 + b"\r\n\r\n",
    }.items():
        answer = raw_exchange(proxy, request + next_request, quiet=0.5)
        got[name] = [int(part.split()[0]) for part in answer.split(b"HTTP/1.1 ")[1:]]
    assert got == {"unknown coding": [400], "chunked twice": [400], "endless length": [413]}


def test_post_to_health_needs_the_key(proxy: Any) -> None:
    # GET /health is open to all; a POST to it must not read a body for a client without the key
    proxy.auth_token = "K"
    assert raw_call(proxy, b"POST /health HTTP/1.1\r\nHost: localhost\r\nContent-Length: 2\r\n\r\n{}") == 401


def test_body_in_tiny_chunks_takes_little_memory(proxy: Any) -> None:
    pieces = 200_000
    chunked = b"Transfer-Encoding: chunked\r\n\r\n" + b"2\r\n[]\r\n" * pieces + b"0\r\n\r\n"
    tracemalloc.start()
    try:
        assert raw_call(proxy, HEAD + chunked) == 400  # not a JSON object
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 5_000_000, f"{peak} bytes of memory for a body of {2 * pieces}"


def test_body_is_never_read_as_the_next_request(proxy: Any) -> None:
    inner = b"POST /v1/embeddings HTTP/1.1\r\nHost: localhost\r\nContent-Length: 2\r\n\r\n{}"
    length = b"Content-Length: %d\r\n" % len(inner)
    chunked = b"Transfer-Encoding: chunked\r\n"
    start = len(STATE["seen"])
    answers = {}
    for name, head in {
        "GET": b"GET /health HTTP/1.1\r\nHost: localhost\r\n" + length,
        "GET chunked": b"GET /health HTTP/1.1\r\nHost: localhost\r\n" + chunked,
        "HEAD": b"HEAD / HTTP/1.1\r\nHost: localhost\r\n" + length,
        "OPTIONS": b"OPTIONS / HTTP/1.1\r\nHost: localhost\r\n" + length,
        "space before the colon": b"POST /nope HTTP/1.1\r\nHost: localhost\r\nX-A : b\r\n" + length,
        "no colon": b"POST /nope HTTP/1.1\r\nHost: localhost\r\njunk\r\n" + length,
        "From line": b"POST /nope HTTP/1.1\r\nHost: localhost\r\nFrom junk\r\n" + length,
    }.items():
        answer = raw_exchange(proxy, head + b"\r\n" + inner, quiet=0.5)
        answers[name] = (answer.count(b"HTTP/1.1 "), int(answer.split()[1]))
    assert (answers, STATE["seen"][start:]) == (
        {
            "GET": (1, 200),
            "GET chunked": (1, 200),
            "HEAD": (1, 200),
            "OPTIONS": (1, 204),
            "space before the colon": (1, 400),
            "no colon": (1, 400),
            "From line": (1, 400),
        },
        [],
    )
    # a client that sent a body with a GET is told that the connection ends
    answer = raw_exchange(proxy, b"GET /health HTTP/1.1\r\nHost: localhost\r\nContent-Length: 2\r\n\r\n{}", quiet=0.5)
    assert b"\r\nConnection: close\r\n" in answer
    # an odd content type is no malformed header
    multipart = HEAD.replace(b"application/json", b"multipart/form-data")
    assert raw_call(proxy, multipart + b"Content-Length: %d\r\n\r\n" % len(BODY) + BODY) == 200
    # without a body the connection stays open for the next request
    twice = raw_exchange(proxy, b"GET /health HTTP/1.1\r\nHost: localhost\r\nContent-Length: 0\r\n\r\n" * 2, quiet=0.5)
    assert twice.count(b"HTTP/1.1 200") == 2
