"""Small helpers: retry wait, host names, route refusal, estimates, flags, files, proxies."""

from __future__ import annotations

import base64
import json
import stat
from argparse import Namespace
from pathlib import Path

import pytest

import copilot_proxy as cp
from tests.helpers import USER, captured_log, tool_history


def test_retry_wait() -> None:
    assert [
        cp._retry_after(h, a)
        for h, a in (
            ("5", 0),
            ("100", 0),
            ("Wed, 21 Oct 2026 07:28:00 GMT", 0),
            (None, 0),
            (None, 2),
            (None, 10),
            ("nan", 0),
            ("-1", 0),
        )
    ] == [5.0, None, None, 1.5, 6.0, 20.0, None, None], "T17 retry wait"


def test_host_names() -> None:
    assert [
        cp.host_name(v)
        for v in ("localhost:4141", "LOCALHOST", "[::1]:80", "::1", "example.com.", "a b", "", "host:abc")
    ] == ["localhost", "localhost", "[::1]", "[::1]", "example.com", None, None, None], "T18 host names"


def test_native_route_refused_or_not() -> None:
    assert [
        cp._route_unsupported(s, b)
        for s, b in (
            (404, b""),
            (400, b'{"error":{"code":"model_not_supported"}}'),
            (400, b"The requested model is not supported"),
            (400, b"context_management: Extra inputs are not permitted"),
            (400, b"prompt is too long"),
            (400, b"thinking is not supported for this model"),
            (429, b""),
            (500, b"model not supported"),
        )
    ] == [True, True, True, False, False, False, False, False], "T19 native route refused or not"


def test_token_estimate() -> None:
    text = {"messages": [{"role": "user", "content": "x" * 370}]}
    image = {"messages": [{"role": "user", "content": [{"type": "image", "source": {"data": "A" * 9000}}]}]}
    assert (
        100 < cp.estimate_tokens(text) < 120,
        1200 < cp.estimate_tokens(image) < 1220,
        cp.estimate_tokens({"messages": []}),
    ) == (True, True, 1), "T20 token estimate"


def test_initiator_and_vision_flags() -> None:
    typed = tool_history(1) + [{"role": "assistant", "content": "a"}] + USER
    pic = [{"role": "user", "content": [{"type": "image", "source": {}}]}]
    assert (
        cp.anthropic_flags({"messages": tool_history(1)}),
        cp.anthropic_flags({"messages": typed}),
        cp.anthropic_flags({"messages": pic}),
        cp.openai_flags({"messages": [{"role": "user", "content": "q"}, {"role": "tool", "content": "r"}]}),
        cp.openai_flags({"input": [{"type": "function_call_output", "output": "r"}]}),
        cp.openai_flags({"messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {}}]}]}),
        cp.openai_flags({"input": [{"role": "user", "content": [{"type": "input_image"}]}]}),
        cp.openai_flags({"input": "plain text"}),
    ) == (
        (True, False),
        (False, False),
        (False, True),
        (True, False),
        (True, False),
        (False, True),
        (False, True),
        (False, False),
    ), "T21 initiator and vision flags"


def test_usage_log(tmp_path: Path) -> None:
    log = cp.UsageLog(str(tmp_path / "sub" / "usage.jsonl"))
    log.record(
        route="native",
        model="m",
        status=200,
        cleared_input_tokens=50,
        usage={"input_tokens": 10, "cache_read_input_tokens": 90, "output_tokens": 5},
    )
    log.record(route="translate", model="m", status=429, usage={"input_tokens": "junk"})
    snap = log.snapshot()
    rows = [json.loads(line) for line in (tmp_path / "sub" / "usage.jsonl").read_text().splitlines()]
    assert (
        snap["requests"],
        snap["errors"],
        snap["input_tokens"],
        snap["cache_hit_ratio"],
        snap["cleared_input_tokens"],
        snap["by_route"]["native"]["requests"],
        snap["by_model"]["m"]["requests"],
        len(rows),
        rows[1]["usage"]["input_tokens"],
    ) == (2, 1, 10, 0.9, 50, 1, 2, 2, 0), "T22 usage log"


def test_token_file_and_sandbox_settings(tmp_path: Path) -> None:
    token = tmp_path / "login" / "github_token"
    cp.save_github_token(token, "  ghu_abc \n")
    assert (
        cp.load_github_token(token),
        stat.S_IMODE(token.stat().st_mode),
        stat.S_IMODE(token.parent.stat().st_mode),
        cp.load_github_token(tmp_path / "none"),
    ) == ("ghu_abc", 0o600, 0o700, None), "T23 token file: 0600, 0700 directory, stripped"
    args = Namespace(token_file=str(token), copilot_config_dir=str(tmp_path / "cfg"), no_copilot_config=False)
    sb = cp.sandbox_settings(args)
    assert (
        sb["sandbox"]["enabled"],
        sb["sandbox"]["allowUnsandboxedCommands"],
        str(token) in sb["sandbox"]["filesystem"]["denyRead"],
        f"Read(/{token})" in sb["permissions"]["deny"],
    ) == (True, False, True, True), "T24 sandbox settings"


def test_https_proxy_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://u:p%40ss@proxy.local:3128")
    monkeypatch.setenv("NO_PROXY", "skip.example")
    via = cp.upstream_proxy("https", "api.example")
    skipped = cp.upstream_proxy("https", "skip.example")
    assert (via, skipped) == (
        ("proxy.local", 3128, {"Proxy-Authorization": "Basic " + base64.b64encode(b"u:p@ss").decode()}),
        None,
    ), "T25 HTTPS_PROXY: host, port, credentials; NO_PROXY"
    monkeypatch.setenv("HTTPS_PROXY", "socks5://proxy.local:1080")
    with pytest.raises(OSError, match="only http:// proxies"):  # T25 socks refused
        cp.upstream_proxy("https", "api.example")


def test_usage_log_that_cannot_be_written_still_counts(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("not a directory")
    log = cp.UsageLog(str(tmp_path / "file" / "usage.jsonl"))
    with captured_log() as text:
        log.record(route="native", model="m", status=200, usage={"input_tokens": 5})
    assert "usage log write failed" in text.getvalue()
    assert (log.snapshot()["requests"], log.snapshot()["input_tokens"]) == (1, 5)
    assert cp.UsageLog(None).snapshot()["requests"] == 0


def test_number_settings_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    values = {}
    for text in ("7", "0", "99", "many"):
        monkeypatch.setenv("COPILOT_PROXY_TEST_NUMBER", text)
        values[text] = cp._env_int("COPILOT_PROXY_TEST_NUMBER", 3, 1, 10)
    monkeypatch.delenv("COPILOT_PROXY_TEST_NUMBER")
    values["unset"] = cp._env_int("COPILOT_PROXY_TEST_NUMBER", 3, 1, 10)
    assert values == {"7": 7, "0": 1, "99": 10, "many": 3, "unset": 3}


def test_json_helpers() -> None:
    assert cp._dumps({"a": "é"}) == '{"a":"é"}'.encode()
    assert cp._dumps({"a": "x\ud83d"}) == b'{"a":"x\\ud83d"}'  # half an emoji: written as an escape
    assert [cp._json_object(raw) for raw in (b'{"a":1}', b"[1]", b"{bad", b"", None, 5)] == [
        {"a": 1},
        {},
        {},
        {},
        {},
        {},
    ]
    assert (
        cp._dicts([{"a": 1}, "x", None]),
        cp._dicts("text"),
        cp._dict_get({"a": 1}, "a"),
        cp._dict_get(None, "a"),
    ) == (
        [{"a": 1}],
        [],
        {},
        {},
    )


def test_token_estimate_does_not_read_a_pdf_as_text() -> None:
    pdf = {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": "A" * 1_400_000}}
    assert 1000 < cp.estimate_tokens({"messages": [{"role": "user", "content": [pdf]}]}) < 2000
