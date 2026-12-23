"""Model catalog, model mapping, fitting a request to the model, and the default mode with three models."""

from __future__ import annotations

import json
from typing import Any

import pytest

import copilot_proxy as cp
from tests.helpers import (
    MODELS,
    NATIVE_SSE,
    STATE,
    USER,
    BrokenTokens,
    FakeGitHub,
    FakeTokens,
    call,
    captured_log,
    catalog_for,
    msg,
    start_proxy,
    tool_history,
)

HAIKU, SONNET, OPUS = "claude-haiku-4-5", "claude-sonnet-4-6", "claude-opus-4-8"
NATIVE_ONLY = {"supported_endpoints": ["/v1/messages"]}
# an account with 4.x models: one without reasoning effort, one with it, one without listed capabilities
FIT_MODELS = [
    {
        "id": "claude-haiku-4.5",
        **NATIVE_ONLY,
        "capabilities": {
            "type": "chat",
            "limits": {"max_output_tokens": 32000},
            "supports": {"max_thinking_budget": 32000, "min_thinking_budget": 1024, "streaming": True},
        },
    },
    {
        "id": "claude-sonnet-4.6",
        **NATIVE_ONLY,
        "capabilities": {
            "type": "chat",
            "supports": {
                "adaptive_thinking": True,
                "max_thinking_budget": 32000,
                "reasoning_effort": ["low", "medium", "high", "max"],
            },
        },
    },
    {"id": "claude-opus-4.8", "capabilities": {"type": "chat"}, **NATIVE_ONLY},
]
ADAPTIVE = {"type": "adaptive", "display": "omitted"}


def new_model(mid: str, out: int, **supports: Any) -> dict[str, Any]:
    return {
        "id": mid,
        "supported_endpoints": ["/v1/messages", "/chat/completions"],
        "capabilities": {
            "type": "chat",
            "limits": {"max_output_tokens": out, "max_prompt_tokens": 128000},
            "supports": {"max_thinking_budget": 32000, "min_thinking_budget": 1024, **supports},
        },
    }


# The three default models, with the capabilities Copilot listed for the 4.x models on 2026-11-26 (no account
# with 5.5 or 5.6 was available).
NEW_MODELS = [
    new_model("claude-sonnet-5.6", 64000, adaptive_thinking=True, reasoning_effort=["low", "medium", "high", "max"]),
    new_model(
        "claude-opus-5.6", 64000, adaptive_thinking=True, reasoning_effort=["low", "medium", "high", "xhigh", "max"]
    ),
    new_model("claude-haiku-5.5", 32000),
]


def proxy_with(base: str, models: list[dict[str, Any]], any_model: bool = True) -> Any:
    """A proxy whose catalog was loaded while the fake upstream listed `models`."""
    STATE["models"] = models
    proxy = start_proxy(base, any_model=any_model)
    STATE["models"] = MODELS
    return proxy


@pytest.fixture
def fit(base: str) -> Any:
    return proxy_with(base, FIT_MODELS)


@pytest.fixture
def fresh(base: str) -> Any:
    """The default mode end to end: a Copilot account that serves the three default models."""
    return proxy_with(base, NEW_MODELS, any_model=False)


def sent(proxy: Any, model: str, **fields: Any) -> dict[str, Any]:
    """What Copilot receives for this request."""
    headers = {"anthropic-beta": "a-1,per-turn-control-2026-07-01,effort-2025-11-24"}
    status = call(proxy, "POST", "/v1/messages", msg(model, **fields), headers=headers)[0]
    _, body, hdr = STATE["seen"][-1]
    return {
        **body,
        "status": status,
        "betas": {k.lower(): v for k, v in hdr.items()}.get("anthropic-beta"),
        "initiator": hdr.get("X-Initiator"),
    }


def per_turn(effort: str) -> list[dict[str, Any]]:
    return tool_history(1) + [{"role": "system", "content": [], "output_config": {"effort": effort}}]


def test_full_catalog_mapping(base: str) -> None:
    STATE["models"] = [
        {"id": i, "capabilities": {"type": t}}
        for i, t in (
            ("claude-sonnet-4.6", "chat"),
            ("claude-sonnet-4", "chat"),
            ("claude-opus-4.8", "chat"),
            ("claude-haiku-4.5", "chat"),
            ("gpt-4.1", "chat"),
            ("text-embedding-3-small", "embeddings"),
        )
    ]
    cat = catalog_for(FakeTokens(base))
    names = [
        "claude-sonnet-4-6-20260101",
        "claude-sonnet-4-6[1m]",
        "claude-haiku-4-5",
        "claude-opus-5-5",
        "claude-3-5-sonnet-latest",
        "gpt-4.1",
        "mystery",
        "text-embedding-3-small",
        "claude-sonnet-4",
    ]
    assert [cat.resolve_model(n) for n in names] == [
        "claude-sonnet-4.6",
        "claude-sonnet-4.6",
        "claude-haiku-4.5",
        "claude-opus-4.8",
        "claude-sonnet-4.6",
        "gpt-4.1",
        "claude-sonnet-4.6",
        "claude-sonnet-4.6",
        "claude-sonnet-4",
    ], "T9 models: full catalog mapping"
    assert (cat.newest("opus"), cat.newest("haiku"), cat.chat_model_ids()) == (
        "claude-opus-4.8",
        "claude-haiku-4.5",
        ["claude-haiku-4.5", "claude-opus-4.8", "claude-sonnet-4", "claude-sonnet-4.6", "gpt-4.1"],
    ), "T10 models: newest per family, chat ids"


def test_default_mode_maps_by_family(base: str) -> None:
    only = catalog_for(FakeTokens(base), any_model=False)
    assert (
        [only.resolve_model(n) for n in ("claude-opus-4-8-20260101", "haiku", "gpt-4.1", "")] + [only.missing()]
    ) == [
        "claude-opus-5.6",
        "claude-haiku-5.5",
        "claude-sonnet-5.6",
        "claude-sonnet-5.6",
        ["claude-opus-5.6", "claude-haiku-5.5"],
    ], "T11 models: default mode maps by family"


def test_forced_main_model(base: str) -> None:
    forced = cp.ModelCatalog(FakeTokens(base), primary="opus")
    assert (forced.resolve_model("claude-sonnet-4-6"), forced.resolve_model("claude-haiku-4-5")) == (
        "claude-opus-5.6",
        "claude-haiku-5.5",
    ), "T12 models: -m forces the main model"
    with pytest.raises(SystemExit, match="gpt-4.1: only"):  # T12: a model outside the three is refused
        cp.ModelCatalog(FakeTokens(base), primary="gpt-4.1")


def test_claude_code_env(base: str) -> None:
    only = catalog_for(FakeTokens(base), any_model=False)
    env = cp.claude_code_env("http://127.0.0.1:4141", only, None, None)
    sock = cp.claude_code_env("http://localhost", only, None, None, unix_socket="/tmp/p.sock", auth_token="k")
    assert (
        env["ANTHROPIC_MODEL"],
        env["ANTHROPIC_DEFAULT_OPUS_MODEL"],
        env["CLAUDE_CODE_SUBAGENT_MODEL"],
        env["ANTHROPIC_AUTH_TOKEN"],
        env["CLAUDE_CODE_AUTO_MODE_SERVER"],
        env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"],
        "ANTHROPIC_UNIX_SOCKET" in env,
        sock["ANTHROPIC_UNIX_SOCKET"],
        sock["ANTHROPIC_AUTH_TOKEN"],
    ) == (
        "claude-sonnet-5.6",
        "claude-opus-5.6",
        "claude-haiku-5.5",
        "dummy",
        "0",
        "200000",
        False,
        "/tmp/p.sock",
        "k",
    ), "T13 Claude Code env"


def test_effort_is_fitted_to_the_model(fit: Any) -> None:
    fmt = {"format": {"type": "json_schema"}}
    a = sent(fit, HAIKU, output_config={"effort": "medium"})
    b = sent(fit, HAIKU, output_config={"effort": "high", **fmt})
    assert (a["status"], "output_config" in a, b["output_config"]) == (200, False, fmt), (
        "X4 effort: removed for a model without reasoning effort, other output settings kept"
    )
    assert [sent(fit, SONNET, output_config={"effort": e})["output_config"] for e in ("xhigh", "medium", "max")] == [
        {"effort": "high"},
        {"effort": "medium"},
        {"effort": "max"},
    ], "X5 effort: lowered to the nearest level the model has; a listed level is not touched"
    assert (
        sent(fit, OPUS, output_config={"effort": "xhigh"})["output_config"],
        sent(fit, SONNET, output_config={"effort": "turbo"})["output_config"],
    ) == ({"effort": "xhigh"}, {"effort": "turbo"}), (
        "X6 effort: unchanged when Copilot lists no capabilities for the model, or the value is not a known level"
    )
    low = {"max_tokens": 9, "messages": USER, "output_config": {"effort": "low"}}
    cp.fit_to_model(low, {"reasoning_effort": ["high", "max"]})
    assert low["output_config"] == {"effort": "high"}, "X7 effort: below every level the model has -> its lowest"


def test_adaptive_thinking_is_fitted_to_the_model(fit: Any) -> None:
    a = sent(fit, HAIKU, max_tokens=128000, thinking=ADAPTIVE)
    assert (
        a["thinking"],
        a["max_tokens"],
        sent(fit, HAIKU, max_tokens=1500, thinking=ADAPTIVE).get("thinking"),
        sent(fit, SONNET, max_tokens=128000, thinking=ADAPTIVE)["thinking"],
    ) == ({"type": "enabled", "display": "omitted", "budget_tokens": 30976}, 32000, None, ADAPTIVE), (
        "X8 adaptive thinking: a fixed budget on a model without it; untouched on a model that has it"
    )


def test_per_turn_effort_message(fit: Any) -> None:
    a = sent(fit, HAIKU, messages=per_turn("medium"))
    b = sent(fit, SONNET, messages=per_turn("medium"))
    c = sent(fit, SONNET, messages=per_turn("xhigh"))
    assert (
        a["messages"] == tool_history(1),
        a["betas"],
        b["messages"] == per_turn("medium"),
        b["betas"],
        c["messages"] == per_turn("high"),
    ) == (True, "a-1,effort-2025-11-24", True, "a-1,per-turn-control-2026-07-01,effort-2025-11-24", True), (
        "X9 per-turn effort message: removed with its beta for a model without effort; kept or lowered otherwise"
    )
    # the order Claude Code 2.1.332 sends (measured): prompt, per-turn message, tool call, tool result
    real = USER + per_turn("medium")[-1:] + tool_history(1)[1:]
    assert (
        sent(fit, SONNET, messages=real)["initiator"],
        a["initiator"],
        b["initiator"],
        cp.anthropic_flags({"messages": per_turn("medium")}),
        cp.anthropic_flags({"messages": USER + per_turn("x")[-1:]}),
    ) == ("agent", "agent", "agent", (True, False), (False, False)), (
        "X10 a tool follow-up stays agent-initiated wherever the per-turn message sits (after the prompt, or last)"
    )


def test_token_count_is_fitted_like_the_request(fit: Any) -> None:
    # Claude Code's settings, on a model without adaptive thinking or effort: Copilot refuses them (400)
    count = {"model": HAIKU, "messages": per_turn("medium"), "thinking": ADAPTIVE}
    headers = {"anthropic-beta": "a-1,per-turn-control-2026-07-01"}
    assert json.loads(call(fit, "POST", "/v1/messages/count_tokens", count, headers)[2]) == {"input_tokens": 42}
    _, body, hdr = STATE["seen"][-1]
    assert (body, {k.lower(): v for k, v in hdr.items()}["anthropic-beta"]) == (
        {
            "model": "claude-haiku-4.5",
            "messages": tool_history(1),
            "thinking": {"type": "enabled", "display": "omitted", "budget_tokens": 30976},
        },
        "a-1",
    )


def test_55_models_listed_and_mapped(fresh: Any) -> None:
    s, _, b = call(fresh, "GET", "/v1/models")
    listed = json.loads(b)["data"]
    assert (s, [m["id"] for m in listed], all("capabilities" in m for m in listed), fresh.catalog.missing()) == (
        200,
        ["claude-sonnet-5.6", "claude-opus-5.6", "claude-haiku-5.5"],
        True,
        [],
    ), "D1 only the three default models are listed, with Copilot's own entries; none is missing"
    asked = ["claude-fable-5-2", "claude-sonnet-4-6", "claude-opus-4-8", "claude-haiku-4-5-20251001", "gpt-4.1"]
    got = []
    for name in asked:
        status = call(fresh, "POST", "/v1/messages", msg(name))[0]
        got.append((status, STATE["seen"][-1][0], STATE["seen"][-1][1]["model"]))
    assert got == [
        (200, "/v1/messages", m)
        for m in ("claude-sonnet-5.6", "claude-sonnet-5.6", "claude-opus-5.6", "claude-haiku-5.5", "claude-sonnet-5.6")
    ], "D2 every name goes to the default model of its family, on the native route"


def test_55_claude_code_settings(fresh: Any) -> None:
    # what Claude Code 2.1.332 sends when it believes the model is claude-fable-5-2
    code = {
        "max_tokens": 128000,
        "thinking": ADAPTIVE,
        "output_config": {"effort": "medium"},
        "messages": per_turn("medium"),
    }
    betas = {"anthropic-beta": "claude-code-20250219,per-turn-control-2026-07-01,effort-2025-11-24"}
    got = {}
    for name in (SONNET, OPUS, HAIKU):
        status = call(fresh, "POST", "/v1/messages", msg(name, **code), headers=betas)[0]
        _, body, hdr = STATE["seen"][-1]
        sent_betas = {k.lower(): v for k, v in hdr.items()}.get("anthropic-beta", "")
        got[body["model"]] = (
            status,
            body["max_tokens"],
            body["thinking"],
            body.get("output_config"),
            len(body["messages"]),
            "per-turn-control-2026-07-01" in sent_betas,
            hdr.get("X-Initiator"),
        )
    kept = (200, 64000, ADAPTIVE, {"effort": "medium"}, 4, True, "agent")
    fitted = (200, 32000, ADAPTIVE, None, 3, False, "agent")  # Claude 4.7 and later refuse a fixed budget
    assert got == {"claude-sonnet-5.6": kept, "claude-opus-5.6": kept, "claude-haiku-5.5": fitted}, (
        "D3 Claude Code's settings: kept on Sonnet and Opus 5.6; fitted on Haiku 5.5; tool follow-up stays agent"
    )
    efforts = {}
    for name in (SONNET, OPUS):
        call(fresh, "POST", "/v1/messages", msg(name, output_config={"effort": "xhigh"}))
        efforts[STATE["seen"][-1][1]["model"]] = STATE["seen"][-1][1]["output_config"]["effort"]
    assert efforts == {"claude-sonnet-5.6": "high", "claude-opus-5.6": "xhigh"}, (
        "D4 effort xhigh: lowered to high on Sonnet 5.6, kept on Opus 5.6"
    )


def test_settings_of_an_older_model(fresh: Any) -> None:
    # what a client set up for claude-sonnet-4-6 may send; every default model answers 400 to it (Anthropic's thinking
    # configuration reference: "Thinking types by model" and "Sampling parameters")
    old = {"max_tokens": 9000, "temperature": 0.2, "top_p": 0.9, "top_k": 5}
    budget = {"type": "enabled", "budget_tokens": 4096, "display": "summarized"}
    got = {}
    for name in (SONNET, OPUS, HAIKU):
        for kind, thinking in (("enabled", budget), ("disabled", {"type": "disabled"})):
            assert call(fresh, "POST", "/v1/messages", msg(name, **old, thinking=thinking))[0] == 200
            body = STATE["seen"][-1][1]
            assert not {"temperature", "top_p", "top_k"} & set(body)
            got[body["model"], kind] = body.get("thinking")
    adaptive = {"type": "adaptive", "display": "summarized"}
    assert got == {
        ("claude-sonnet-5.6", "enabled"): adaptive,
        ("claude-sonnet-5.6", "disabled"): None,
        ("claude-opus-5.6", "enabled"): adaptive,
        ("claude-opus-5.6", "disabled"): None,
        ("claude-haiku-5.5", "enabled"): adaptive,
        ("claude-haiku-5.5", "disabled"): {"type": "disabled"},  # the one that still allows it
    }
    call(fresh, "POST", "/v1/messages", msg(SONNET, thinking={"type": "disabled"}, output_config={"effort": "max"}))
    assert "thinking" not in STATE["seen"][-1][1]  # Sonnet 5.6 has no form for it


def test_effort_is_lowered_before_thinking_is_switched_off() -> None:
    body = msg("claude-sonnet-5.5", thinking={"type": "disabled"}, output_config={"effort": "xhigh"})
    cp.fit_to_model(body, {"adaptive_thinking": True, "reasoning_effort": ["low", "medium", "high", "max"]})
    # Copilot lists no xhigh for this model: lowered to high first, and up to high it takes between_tools
    assert (body["output_config"], body["thinking"]) == ({"effort": "high"}, {"type": "between_tools"})


@pytest.mark.parametrize("asked", ["disabled", "between_tools"])
def test_thinking_off_in_the_form_each_model_accepts(asked: str) -> None:
    """What the real models answered to each form on 2026-12-23; the forms left out here were refused with 400."""

    def sent_for(model: str, effort: str, *turns: str) -> Any:
        messages = [*USER, *({"role": "system", "content": [], "output_config": {"effort": t}} for t in turns)]
        body = {"model": model, "messages": messages, "thinking": {"type": asked}, "output_config": {"effort": effort}}
        cp.fit_to_model(body, {})
        return body.get("thinking", {}).get("type")

    cases = [("medium", "medium"), ("high",), ("max", "max"), ("medium", "medium", "high"),
             ("medium", "high", "medium")]
    expected = {
        "claude-sonnet-5.5": ["between_tools", "between_tools", None, None, None],
        "claude-haiku-5.5": ["disabled", "disabled", None, None, None],
        "claude-sonnet-5.6": [None] * 5,
        "claude-opus-5.5": [None] * 5,
        "claude-opus-5.6": [None] * 5,
        "claude-sonnet-5": ["disabled"] * 5,
    }
    assert {m: [sent_for(m, *c) for c in cases] for m in expected} == expected


def test_claude_version_of_a_model_id() -> None:
    old = ["claude-3.5-sonnet", "claude-opus-41", "claude-sonnet-4-20250514", "claude-haiku-4.5", "gpt-5.6"]
    new = ["claude-opus-4.7", "claude-opus-5", "claude-sonnet-5.5", "claude-haiku-5-5-20261007", "claude-fable-5.2"]
    assert [cp.adaptive_only(m) for m in old + new] == [False] * 5 + [True] * 5


def test_older_claude_models_keep_their_settings(fit: Any) -> None:
    budget = {"type": "enabled", "budget_tokens": 2048}
    a = sent(fit, HAIKU, max_tokens=9000, temperature=1, thinking=budget)
    b = sent(fit, SONNET, temperature=0.2, thinking={"type": "disabled"})
    assert (a["thinking"], a["temperature"], b["thinking"], b["temperature"]) == (budget, 1, {"type": "disabled"}, 0.2)


def test_55_stream_token_count_and_openai_route(fresh: Any) -> None:
    s, _, b = call(fresh, "POST", "/v1/messages", msg(SONNET, stream=True))
    counts = [
        json.loads(call(fresh, "POST", "/v1/messages/count_tokens", {"model": n, "messages": USER})[2])
        for n in ("sonnet", "opus", "haiku")
    ]
    assert (s, b, counts, STATE["seen"][-1][0]) == (
        200,
        "".join(NATIVE_SSE),
        [{"input_tokens": 42}] * 3,
        "/v1/messages/count_tokens",
    ), "D5 stream forwarded unchanged; exact token count for all three"
    refused = call(fresh, "POST", "/v1/chat/completions", {"model": "gpt-4.1", "messages": USER})[0]
    passed = call(fresh, "POST", "/v1/chat/completions", {"model": "claude-haiku-5.5", "messages": USER})[0]
    assert (refused, passed, STATE["seen"][-1][0], STATE["seen"][-1][1]["model"]) == (
        400,
        200,
        "/chat/completions",
        "claude-haiku-5.5",
    ), "D6 OpenAI route: another model is refused, a default model passes"


def test_55_printed_settings(fresh: Any) -> None:
    env = cp.claude_code_env("http://127.0.0.1:4141", fresh.catalog, None, None)
    assert (
        env["ANTHROPIC_MODEL"],
        env["ANTHROPIC_DEFAULT_OPUS_MODEL"],
        env["ANTHROPIC_DEFAULT_HAIKU_MODEL"],
        env["CLAUDE_CODE_SUBAGENT_MODEL"],
        env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"],
    ) == ("claude-sonnet-5.6", "claude-opus-5.6", "claude-haiku-5.5", "claude-haiku-5.5", "128000"), (
        "D7 printed Claude Code settings name the three default models"
    )


def test_account_without_55(base: str) -> None:
    # the usual fake list has no claude-haiku-5.5: Copilot refuses the model
    without = start_proxy(base, any_model=False)
    STATE["script"] = ["unsupported"]
    s, _, b = call(without, "POST", "/v1/messages", msg("claude-haiku-4-5"))
    text = json.loads(b)["error"]["message"] if s == 400 else b
    assert (
        s,
        text.startswith("The requested model is not supported. (model_not_supported)"),
        "--any-model" in text,
        "it lists claude-sonnet-5.6" in text,
        "\\" in text,
    ) == (400, True, True, True, False), (
        "D8 account without the default model: Copilot's refusal comes back readable, with the way out"
    )


class CountingTokens(FakeTokens):
    """Counts the model list requests through the answers it lets http_json_request give."""

    def __init__(self, base: str, monkeypatch: pytest.MonkeyPatch, *answers: tuple[int, dict[str, Any]]):
        super().__init__(base)
        self.github = FakeGitHub(*answers)
        monkeypatch.setattr(cp, "http_json_request", self.github)


def test_model_list_is_kept_when_a_later_fetch_fails(base: str, monkeypatch: pytest.MonkeyPatch) -> None:
    listed = (200, {"object": "list", "data": MODELS + ["junk", {"no": "id"}]})
    tm = CountingTokens(base, monkeypatch, listed, (503, {"error": "down"}))
    cat = cp.ModelCatalog(tm, any_model=True)
    assert (cat.refresh(0.0), cat.chat_model_ids()) == (True, ["claude-sonnet-5.6", "gpt-test"])
    with captured_log() as log:
        assert cat.refresh(0.0) is True  # the fetch failed: the list from before is still served
    assert "Cannot fetch Copilot models (503)" in log.getvalue()
    assert cat.get_models_payload() == listed[1]
    assert cat.refresh() is True
    assert len(tm.github.calls) == 2  # fresh enough, and no new attempt during the pause after a failure


def test_model_list_fetch_refreshes_the_token_on_401(base: str, monkeypatch: pytest.MonkeyPatch) -> None:
    tm = CountingTokens(base, monkeypatch, (401, {"error": "token expired"}), (200, {"data": MODELS}))
    cat = cp.ModelCatalog(tm, any_model=True)
    assert (cat.refresh(0.0), tm.refreshes, len(tm.github.calls)) == (True, 1, 2)
    assert tm.github.calls[0][1] == f"{base}/models"


def test_model_list_without_a_copilot_token(base: str) -> None:
    cat = cp.ModelCatalog(BrokenTokens(base), any_model=True)
    with captured_log() as log:
        assert cat.refresh(0.0) is False
    assert "token exchange failed" in log.getvalue()
    assert cat.resolve_model("claude-sonnet-4-6-20260101") == "claude-sonnet-4.6"  # no list: the dotted name
    assert cat.resolve_model("") == "claude-sonnet-5.6"
    with pytest.raises(cp.UpstreamError, match="model list is not available"):
        cat.get_models_payload()


def test_newest_version_wins_when_the_preferred_model_is_not_listed(base: str) -> None:
    ids = ("claude-opus-4.1", "claude-opus-4.10", "claude-opus-4.8", "claude-opus-4", "claude-sonnet-4.6")
    STATE["models"] = [{"id": i, "capabilities": {"type": "chat"}} for i in ids]
    cat = catalog_for(FakeTokens(base))
    assert (cat.newest("opus"), cat.newest("haiku"), cat.resolve_model("claude-opus-5-5")) == (
        "claude-opus-4.10",
        None,
        "claude-opus-4.10",
    )
    assert cat.resolve_model("claude-haiku-4-5") == "claude-sonnet-4.6"  # no haiku at all: the newest sonnet
    assert (cat.max_output_tokens("claude-opus-4"), cat.supports("nope")) == (None, {})


def test_small_model_option_takes_haiku_requests(base: str) -> None:
    cat = cp.ModelCatalog(FakeTokens(base), small="gpt-test", any_model=True)
    assert (cat.resolve_model("claude-haiku-4-5"), cat.small, cat.primary) == ("gpt-test", "gpt-test", None)
