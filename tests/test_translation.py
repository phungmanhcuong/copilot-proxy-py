"""Request, response and stream translation between the Anthropic and OpenAI formats."""

from __future__ import annotations

import json
from typing import Any

import copilot_proxy as cp
from tests.helpers import events


def test_request_translation() -> None:
    schema = {"type": "object", "properties": {"a": {"type": "integer"}}}
    req = {
        "model": "x",
        "max_tokens": 9000,
        "stream": True,
        "temperature": 0.2,
        "stop_sequences": ["END"],
        "metadata": {"user_id": "u" * 80},
        "system": [{"type": "text", "text": "S1"}, {"type": "text", "text": "S2"}],
        "messages": [
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "t", "signature": "s"},
                    {"type": "text", "text": "calling"},
                    {"type": "tool_use", "id": "tu1", "name": "get", "input": {"a": 1}},
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "tu1",
                        "is_error": True,
                        "content": [
                            {"type": "text", "text": "boom"},
                            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}},
                        ],
                    },
                    {"type": "text", "text": "next"},
                ],
            },
        ],
        "tools": [
            {"name": "get", "description": "d", "input_schema": schema},
            {"type": "web_search_20250305", "name": "web_search"},
        ],
        "tool_choice": {"type": "any"},
    }
    out, agent, vision = cp.anthropic_to_openai_request(req, "gpt-test", 4096)
    call_args = out["messages"][2]["tool_calls"][0]["function"].pop("arguments")
    assert out == {
        "model": "gpt-test",
        "messages": [
            {"role": "system", "content": "S1\n\nS2"},
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "content": "calling",
                "tool_calls": [{"id": "tu1", "type": "function", "function": {"name": "get"}}],
            },
            {"role": "tool", "tool_call_id": "tu1", "content": "Error: boom"},
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                    {"type": "text", "text": "next"},
                ],
            },
        ],
        "stream": True,
        "stream_options": {"include_usage": True},
        "max_tokens": 4096,
        "temperature": 0.2,
        "stop": ["END"],
        "user": "u" * 64,
        "tools": [{"type": "function", "function": {"name": "get", "parameters": schema, "description": "d"}}],
        "tool_choice": "required",
    }, "T1 request: whole payload"
    assert (json.loads(call_args), agent, vision) == ({"a": 1}, True, True), (
        "T2 request: tool arguments, initiator, vision"
    )
    out, agent, vision = cp.anthropic_to_openai_request(
        {
            "system": "S",
            "messages": [
                {"role": "user", "content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]},
                {"role": "assistant", "content": "x"},
                {"role": "user", "content": "y"},
            ],
            "tool_choice": {"type": "tool", "name": "get"},
            "tools": [{"name": "get"}],
        },
        "m",
    )
    assert (
        out["messages"],
        out["stream"],
        "max_tokens" in out,
        out["tool_choice"],
        out["tools"][0]["function"]["parameters"],
        agent,
        vision,
    ) == (
        [
            {"role": "system", "content": "S"},
            {"role": "user", "content": "a\nb"},
            {"role": "assistant", "content": "x"},
            {"role": "user", "content": "y"},
        ],
        False,
        False,
        {"type": "function", "function": {"name": "get"}},
        {"type": "object", "properties": {}},
        False,
        False,
    ), "T3 request: plain text turn"


def test_response_translation() -> None:
    resp = {
        "id": "c9",
        "choices": [
            {"message": {"content": "hello", "reasoning_text": "think"}, "finish_reason": "stop"},
            {
                "message": {"tool_calls": [{"id": "call_1", "function": {"name": "get", "arguments": '{"a":1}'}}]},
                "finish_reason": "tool_calls",
            },
        ],
        "usage": {"prompt_tokens": 100, "completion_tokens": 5, "prompt_tokens_details": {"cached_tokens": 60}},
    }
    assert cp.openai_to_anthropic_response(resp, "m") == {
        "id": "msg_c9",
        "type": "message",
        "role": "assistant",
        "model": "m",
        "content": [
            {"type": "thinking", "thinking": "think", "signature": ""},
            {"type": "text", "text": "hello"},
            {"type": "tool_use", "id": "call_1", "name": "get", "input": {"a": 1}},
        ],
        "stop_reason": "tool_use",
        "stop_sequence": None,
        "usage": {"input_tokens": 40, "output_tokens": 5, "cache_read_input_tokens": 60},
    }, "T4 response: thinking, text, tool call, usage"
    cut = cp.openai_to_anthropic_response({"choices": [{"message": {"content": "x"}, "finish_reason": "length"}]}, "m")
    empty = cp.openai_to_anthropic_response({"choices": []}, "m")
    bad = cp.openai_to_anthropic_response(
        {"choices": [{"message": {"tool_calls": [{"id": "c", "function": {"name": "f", "arguments": "{oops"}}]}}]}, "m"
    )
    assert (cut["stop_reason"], empty["content"], empty["stop_reason"], bad["content"][0]["input"]) == (
        "max_tokens",
        [{"type": "text", "text": ""}],
        "end_turn",
        {"raw": "{oops"},
    ), "T5 response: length, empty, malformed arguments"


def test_stream_translation() -> None:
    tr = cp.StreamTranslator("m")
    out: list[bytes] = []

    def tool(index: int, **parts: Any) -> dict[str, Any]:
        call_id = {"id": parts.pop("id")} if "id" in parts else {}
        return {"choices": [{"delta": {"tool_calls": [{"index": index, **call_id, "function": parts}]}}]}

    for chunk in [
        {"id": "c7", "choices": [{"delta": {"reasoning_text": "r"}}]},
        {"choices": [{"delta": {"content": "a"}}]},
        {"choices": [{"delta": {"content": "b"}}]},
        tool(0, id="call_a", name="f", arguments='{"x"'),
        tool(1, id="call_b", name="g", arguments="{}"),
        tool(0, arguments=":1}"),
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5}},
    ]:
        out += tr.feed(chunk)
    out += tr.finalize()
    evs = events(out)
    assert [(e, d.get("index"), (d.get("content_block") or d.get("delta") or {}).get("type")) for e, d in evs] == [
        ("message_start", None, None),
        ("content_block_start", 0, "thinking"),
        ("content_block_delta", 0, "thinking_delta"),
        ("content_block_delta", 0, "signature_delta"),
        ("content_block_stop", 0, None),
        ("content_block_start", 1, "text"),
        ("content_block_delta", 1, "text_delta"),
        ("content_block_delta", 1, "text_delta"),
        ("content_block_stop", 1, None),
        ("content_block_start", 2, "tool_use"),
        ("content_block_delta", 2, "input_json_delta"),
        ("content_block_stop", 2, None),
        ("content_block_start", 3, "tool_use"),
        ("content_block_delta", 3, "input_json_delta"),
        ("content_block_stop", 3, None),
        ("message_delta", None, None),
        ("message_stop", None, None),
    ], "T6 stream: event order"
    tools = [
        (d["content_block"]["id"], d["content_block"]["name"])
        for e, d in evs
        if e == "content_block_start" and d["content_block"]["type"] == "tool_use"
    ]
    args = [d["delta"]["partial_json"] for _, d in evs if d.get("delta", {}).get("type") == "input_json_delta"]
    last = [d for e, d in evs if e == "message_delta"][0]
    assert (tools, args, last["delta"]["stop_reason"], last["usage"], evs[0][1]["message"]["id"], tr.finalize()) == (
        [("call_a", "f"), ("call_b", "g")],
        ['{"x":1}', "{}"],
        "tool_use",
        {"input_tokens": 10, "output_tokens": 5},
        "msg_c7",
        [],
    ), "T7 stream: tool blocks, arguments, stop reason, usage, id"
    odd = cp.StreamTranslator("m")
    fed = odd.feed({"choices": [{"delta": {"tool_calls": [{"index": None, "function": {"name": "f"}}, "junk"]}}]})
    assert (len(fed), len(odd.finalize()) > 0) == (1, True), "T8 stream: tool call without an index"


def test_request_translation_of_images_and_tool_results() -> None:
    url_image = {"type": "image", "source": {"type": "url", "url": "https://img.example/a.png"}}
    req = {
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "look"}, url_image]},
            {"role": "assistant", "content": [{"type": "tool_use", "name": "shot", "input": '{"raw":1}'}]},
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "t1", "content": "plain"},
                    {"type": "tool_result", "tool_use_id": "t2", "is_error": True, "content": []},
                    {"type": "tool_result", "tool_use_id": "t3", "content": ["a", {"type": "text", "text": "b"}]},
                    {"type": "image", "source": {"type": "file", "file_id": "f1"}},
                    {"type": "image", "source": "junk"},
                ],
            },
        ],
        "tools": ["junk", {"description": "no name"}, {"name": "shot", "type": "custom"}],
        "tool_choice": {"type": "auto"},
        "top_p": 0.5,
    }
    out, agent, vision = cp.anthropic_to_openai_request(req, "m")
    call = out["messages"][1]["tool_calls"][0]
    assert out["messages"][0] == {
        "role": "user",
        "content": [
            {"type": "text", "text": "look"},
            {"type": "image_url", "image_url": {"url": "https://img.example/a.png"}},
        ],
    }
    assert (out["messages"][1]["content"], call["function"], call["id"].startswith("call_")) == (
        None,
        {"name": "shot", "arguments": '{"raw":1}'},
        True,
    )
    assert out["messages"][2:] == [
        {"role": "tool", "tool_call_id": "t1", "content": "plain"},
        {"role": "tool", "tool_call_id": "t2", "content": "Error"},
        {"role": "tool", "tool_call_id": "t3", "content": "a\nb"},
    ]  # an image that is neither base64 nor a URL has no OpenAI form and is left out
    assert (out["tool_choice"], [t["function"]["name"] for t in out["tools"]], out["top_p"]) == ("auto", ["shot"], 0.5)
    assert (agent, vision) == (True, True)


def test_usage_translation() -> None:
    assert cp.openai_usage({}) == {}
    assert cp.openai_usage({"prompt_tokens": 100, "completion_tokens": 5}) == {"input_tokens": 100, "output_tokens": 5}
    assert cp.openai_usage(
        {"input_tokens": 100, "output_tokens": 7, "input_tokens_details": {"cached_tokens": 60}}
    ) == {"input_tokens": 40, "cache_read_input_tokens": 60, "output_tokens": 7}
    assert cp.openai_usage({"input_tokens": "many"}) == {}
    assert cp.anthropic_usage("junk") == {"input_tokens": 0, "output_tokens": 0}
    assert [cp.map_finish_reason(r) for r in ("stop", "length", "function_call", "content_filter", None, "new")] == [
        "end_turn",
        "max_tokens",
        "tool_use",
        "refusal",  # the filter cut the answer off; end_turn would present it as complete
        "end_turn",
        "end_turn",
    ]


def test_tool_arguments_in_a_response() -> None:
    def arguments(raw: object) -> object:
        calls = [{"id": "c", "function": {"name": "f", "arguments": raw}}]
        answer = cp.openai_to_anthropic_response({"choices": [{"message": {"tool_calls": calls}}]}, "m")
        return answer["content"][0]["input"]

    assert [arguments(raw) for raw in ({"a": 1}, '{"a": 2}', "  ", None)] == [{"a": 1}, {"a": 2}, {}, {}]


def test_tool_call_cut_off_by_the_output_limit_is_not_reported_as_complete() -> None:
    half = [{"index": 0, "id": "c1", "function": {"name": "Write", "arguments": '{"path":"a","content":"hal'}}]
    whole = cp.openai_to_anthropic_response(
        {"choices": [{"message": {"tool_calls": half}, "finish_reason": "length"}]}, "m"
    )
    tr = cp.StreamTranslator("m")
    out = tr.feed({"choices": [{"delta": {"tool_calls": half}}]})
    out += tr.feed({"choices": [{"delta": {}, "finish_reason": "length"}]}) + tr.finalize()
    streamed = [d["delta"]["stop_reason"] for e, d in events(out) if e == "message_delta"]
    assert (whole["stop_reason"], streamed) == ("max_tokens", ["max_tokens"])


def test_documents_are_translated_or_named_as_missing() -> None:
    pdf = {"type": "document", "title": "a.pdf",
           "source": {"type": "base64", "media_type": "application/pdf", "data": "JVBERi0="}}
    plain = {"type": "document", "source": {"type": "text", "media_type": "text/plain", "data": "the notes"}}
    blocks = {"type": "document", "source": {"type": "content", "content": [{"type": "text", "text": "part"}]}}
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}}
    pictures = {"type": "document", "title": "b", "source": {"type": "content", "content": [image]}}
    assert "Document b not included" in cp._document_text(pictures)
    pictures["source"]["content"].insert(0, {"type": "text", "text": "page one"})
    assert cp._document_text(pictures).startswith("page one\n[Document b not included")
    result = {"type": "tool_result", "tool_use_id": "t1", "content": [pdf]}
    turn = {"role": "user", "content": [result, {"type": "text", "text": "sum up"}, plain, blocks]}
    out = cp.anthropic_to_openai_request({"messages": [turn]}, "m")[0]["messages"]
    note = "[Document a.pdf not included: the proxy cannot pass this file type to this model]"
    assert out == [
        {"role": "tool", "tool_call_id": "t1", "content": note},
        {"role": "user", "content": "sum up\nthe notes\npart"},
    ]
