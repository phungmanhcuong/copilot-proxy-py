"""The shortcuts taken for speed give the same results as the full work: the JSON item count, the scan of a
forwarded stream for token counts, and the image check of a request."""

from __future__ import annotations

import json
import time
from typing import Any, Iterator

import pytest

import copilot_proxy as cp
from tests.helpers import USER, msg, raw_call

STREAM = (
    b'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":7}}}\n\n'
    b'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"text":"usage"}}\n\n'
    b'event: message_delta\ndata: {"type":"message_delta","usage":{"output_tokens":3},'
    b'"context_management":{"applied_edits":[]}}\n\n'
    b'data: {"type":"message_stop"}'  # the last line has no line break
)
MARKS = (b'"usage"', b'"context_management"')


def post(proxy: Any, body: bytes) -> int:
    head = b"POST /v1/messages HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: %d\r\n\r\n" % len(body)
    return raw_call(proxy, head + body)


def test_json_item_limit_at_its_edges(proxy: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    body = json.dumps(msg()).encode()
    items = body.count(b",") + body.count(b"[") + body.count(b"{")
    monkeypatch.setattr(cp, "MAX_JSON_ITEMS", items)
    at_limit = post(proxy, body)
    monkeypatch.setattr(cp, "MAX_JSON_ITEMS", items - 1)
    one_over = post(proxy, body)
    monkeypatch.setattr(cp, "MAX_JSON_ITEMS", 20)
    assert (at_limit, one_over, post(proxy, b"," * 20), post(proxy, b"," * 21), post(proxy, b"[" * 21)) == (
        200,
        413,
        400,  # 20 items in 20 bytes: not over the limit, then not JSON
        413,
        413,
    )


class Pieces:
    """An upstream answer that arrives in the given pieces."""

    def __init__(self, pieces: list[bytes]):
        self.pieces = pieces

    def blocks(self) -> Iterator[bytes]:
        yield from self.pieces


def relay(pieces: list[bytes]) -> tuple[bytes, list[dict[str, Any]]]:
    """What Handler._relay forwards and the events it hands on, for an upstream answer in these pieces."""
    handler = cp.Handler.__new__(cp.Handler)
    sent: list[bytes] = []
    seen: list[dict[str, Any]] = []
    handler._begin_sse = lambda: None  # type: ignore[method-assign]
    handler._chunk = sent.append  # type: ignore[method-assign]
    handler._end_chunks = lambda: None  # type: ignore[method-assign]
    cp.Handler._relay(handler, Pieces(pieces), seen.append, MARKS)  # type: ignore[arg-type]
    return b"".join(sent), seen


def splits(data: bytes) -> Iterator[list[bytes]]:
    """Every way to cut the stream into two pieces, and into three with the second cut 7 bytes after the first."""
    for i in range(len(data) + 1):
        yield [data[:i], data[i:]]
        yield [data[:i], data[i:i + 7], data[i + 7:]]


def test_stream_scan_finds_the_same_events_wherever_the_pieces_are_cut() -> None:
    expected = [
        json.loads(line[5:])
        for line in STREAM.split(b"\n")
        if line.startswith(b"data:") and any(m in line for m in MARKS)
    ]
    assert [e["type"] for e in expected] == ["message_start", "content_block_delta", "message_delta"]
    for pieces in [[STREAM], *splits(STREAM), [bytes([b]) for b in STREAM]]:
        assert relay(pieces) == (STREAM, expected), pieces


def test_an_event_of_some_megabytes_in_small_pieces_is_forwarded_at_once() -> None:
    event = b'data: {"x":"' + b"a" * (4 << 20) + b'"}\r\n\r\ndata: [DONE]\n\n'
    start = time.monotonic()
    assert relay([event[i:i + 1400] for i in range(0, len(event), 1400)]) == (event, [])
    assert time.monotonic() - start < 2  # 0.02 s; it was 8.6 s when each piece copied all before it


IMAGE = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AA=="}}


@pytest.mark.parametrize(
    ("content", "vision"),
    [
        ("text only", False),
        ([{"type": "text", "text": "hi"}], False),
        ([{"type": "text", "text": "hi"}, IMAGE], True),
        ([{"type": "tool_result", "tool_use_id": "t", "content": [IMAGE]}], True),
        ([{"type": "tool_result", "tool_use_id": "t", "content": "image"}], False),
        ([{"type": "tool_use", "id": "t", "name": "x", "input": {"content": [IMAGE]}}], False),
        ([{"type": "other", "content": [IMAGE]}], False),  # an image counts at the top or in a tool result only
        (["image", None, 3, [IMAGE]], False),
        (None, False),
    ],
)
def test_image_check(content: Any, vision: bool) -> None:
    messages = [*USER, {"role": "assistant", "content": "ok"}, {"role": "user", "content": content}]
    assert cp.anthropic_flags({"messages": messages})[1] is vision
