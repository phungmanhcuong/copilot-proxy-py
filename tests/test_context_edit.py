"""Server-side context editing: the edits that are added, and what happens over the wire."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

import copilot_proxy as cp
from tests import helpers
from tests.helpers import NATIVE, NATIVE_ANSWER, STATE, call, msg, seen_since, start_proxy, tool_history


def keep(n: int, mode: str = "tools", **extra: Any) -> Any:
    cm = cp.context_management_for({"messages": tool_history(n), **extra}, mode)
    return cm and [e["keep"]["value"] for e in cm["edits"]]


@pytest.fixture
def default_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    """The default trigger, keep count and step, whatever the environment of this run sets."""
    monkeypatch.setattr(cp, "CLEAR_TRIGGER", 100000)
    monkeypatch.setattr(cp, "CLEAR_KEEP", 3)
    monkeypatch.setattr(cp, "CLEAR_STEP", 10)


@pytest.mark.usefixtures("default_steps")
def test_kept_tool_results_per_step() -> None:
    assert ([keep(n) for n in (3, 5, 13, 19, 23)] + [keep(13, "off")]) == [None, [3], [3], [9], [3], None], (
        "T14 context edit: kept tool results per step"
    )


@pytest.mark.usefixtures("default_steps")
def test_client_edits_are_kept() -> None:
    think = {"thinking": {"type": "enabled", "budget_tokens": 2000}}
    own_tools = {"context_management": {"edits": [{"type": "clear_tool_uses_20250919"}]}}
    own_think = {"context_management": {"edits": [{"type": "clear_thinking_20251015", "keep": "all"}], "x": 1}}
    both = cp.context_management_for({"messages": tool_history(13), **think, **own_think}, "both")
    assert (
        cp.context_management_for({"messages": tool_history(13), **own_tools}, "tools"),
        both and ([e["type"] for e in both["edits"]], both["edits"][0]["keep"], both["x"]),
        keep(2, "thinking", **think),
        keep(2, "thinking"),
        cp.context_management_for({"messages": tool_history(13), "context_management": "x"}, "tools"),
    ) == (None, (["clear_thinking_20251015", "clear_tool_uses_20250919"], "all", 1), [1], None, None), (
        "T15 context edit: the client's own edits are kept; thinking first"
    )


def test_cleared_tokens() -> None:
    ev = {
        "type": "message_delta",
        "delta": {
            "context_management": {
                "applied_edits": [{"cleared_input_tokens": 300}, {"cleared_input_tokens": 200}, {"other": 1}]
            }
        },
    }
    assert (cp.cleared_input_tokens(ev), cp.cleared_input_tokens({"type": "x"}), cp.cleared_input_tokens("junk")) == (
        500,
        None,
        None,
    ), "T16 cleared tokens"


def test_edit_added_with_its_beta(base: str) -> None:
    p = start_proxy(base)
    p.context_edit = "tools"
    call(p, "POST", "/v1/messages", msg(messages=tool_history(13)), headers={"anthropic-beta": "a-1"})
    _, sent, hdr = STATE["seen"][-1]
    call(p, "POST", "/v1/messages", msg(messages=tool_history(2)))
    assert (
        [e["keep"]["value"] for e in sent["context_management"]["edits"]],
        {k.lower(): v for k, v in hdr.items()}.get("anthropic-beta"),
        "context_management" in STATE["seen"][-1][1],
    ) == ([3], "a-1,context-management-2025-06-27", False), (
        "X1 context edit added with its beta; not below the keep count"
    )


def test_copilot_refuses_the_added_edit(base: str) -> None:
    p = start_proxy(base)
    p.context_edit = "tools"
    STATE["script"], mark = ["cm-refused"], len(STATE["seen"])
    s, _, _ = call(p, "POST", "/v1/messages", msg(messages=tool_history(13)))
    again = seen_since(mark)
    call(p, "POST", "/v1/messages", msg(messages=tool_history(13)))
    assert (s, ["context_management" in x[1] for x in again], "context_management" in STATE["seen"][-1][1]) == (
        200,
        [True, False],
        True,
    ), "X2 Copilot refuses the added edit: sent again as the client wrote it; still tried next time"


def test_model_does_not_support_the_edit(base: str) -> None:
    p = start_proxy(base)
    p.context_edit = "tools"
    STATE["script"] = ["cm-unsupported"]
    s, _, _ = call(p, "POST", "/v1/messages", msg(messages=tool_history(13)))
    call(p, "POST", "/v1/messages", msg(messages=tool_history(13)))
    assert (s, "context_management" in STATE["seen"][-1][1]) == (200, False), (
        "X3 the model does not support it: not added again for that model"
    )


def test_refused_edit_leaves_the_clients_own_edit(base: str) -> None:
    p = start_proxy(base)
    p.context_edit = "tools"
    own = {"edits": [{"type": "clear_thinking_20251015", "keep": "all"}]}
    STATE["script"], mark = ["cm-refused"], len(STATE["seen"])
    s, _, _ = call(p, "POST", "/v1/messages", msg(messages=tool_history(13), context_management=own))
    first, again = (x[1]["context_management"] for x in seen_since(mark))
    assert (s, [e["type"] for e in first["edits"]], again) == (
        200,
        ["clear_thinking_20251015", "clear_tool_uses_20250919"],
        own,
    ), "Copilot refuses the added edit: the second request carries only the client's own context_management"


def test_cleared_tokens_of_a_whole_answer_are_recorded(base: str, monkeypatch: pytest.MonkeyPatch) -> None:
    applied = {"applied_edits": [{"type": "clear_tool_uses_20250919", "cleared_input_tokens": 700}]}
    monkeypatch.setattr(helpers, "NATIVE_ANSWER", {**helpers.NATIVE_ANSWER, "context_management": applied})
    p = start_proxy(base)
    assert call(p, "POST", "/v1/messages", msg())[0] == 200
    assert p.usage.snapshot()["cleared_input_tokens"] == 700


@pytest.mark.usefixtures("default_steps")
@pytest.mark.parametrize("stream", [True, False])
def test_fixed_keep_once_the_server_holds_the_cleared_part(
    base: str, stream: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Anthropic's API sets the cleared part where the trigger was passed (here after 21 tool uses) and leaves it. A
    `keep` that grows with every turn then moves it every time, and the whole prompt is written to the cache again."""
    kept: list[int] = []

    def messages(self: Any, body: dict[str, Any], _step: str) -> None:
        kept.append(body["context_management"]["edits"][0]["keep"]["value"])
        edit = {"type": "clear_tool_uses_20250919", "cleared_input_tokens": 9, "cleared_tool_uses": 21 - kept[-1]}
        done = {"context_management": {"applied_edits": [edit]}, "usage": {"output_tokens": 3}}
        if body.get("stream"):
            self._sse(["event: message_delta\ndata: " + json.dumps({"type": "message_delta", **done}) + "\n\n"])
        else:
            self._json(200, {**NATIVE_ANSWER, **done})

    monkeypatch.setattr(helpers.Upstream, "_messages", messages)
    STATE["models"] = [*helpers.MODELS, {**helpers.MODELS[0], "id": "claude-opus-5.6"}]
    p = start_proxy(base)
    p.context_edit = "tools"
    for n in (21, 22, 23, 24, 25, 33):
        assert call(p, "POST", "/v1/messages", msg(messages=tool_history(n), stream=stream))[0] == 200
    # 21: all but the 11 kept were cleared, as asked. 22: 9 were cleared, not 10, so the server holds its point
    assert kept == [11, 12, 3, 3, 3, 3]
    # another model may be served by another server: it starts with the steps
    call(p, "POST", "/v1/messages", msg("claude-opus-5.6", messages=tool_history(25), stream=stream))
    assert kept[6:] == [5]


@pytest.mark.usefixtures("default_steps")
def test_steps_again_when_the_server_clears_anew_on_every_turn(base: str, monkeypatch: pytest.MonkeyPatch) -> None:
    kept: list[int] = []

    def messages(self: Any, body: dict[str, Any], _step: str) -> None:
        kept.append(body["context_management"]["edits"][0]["keep"]["value"])
        uses = len(body["messages"]) // 2
        cleared = uses - kept[-1] if uses >= 24 else 0
        edit = {"type": "clear_tool_uses_20250919", "cleared_input_tokens": 9, "cleared_tool_uses": cleared}
        self._json(200, {**NATIVE_ANSWER, "context_management": {"applied_edits": [edit]}})

    monkeypatch.setattr(helpers.Upstream, "_messages", messages)
    p = start_proxy(base)
    p.context_edit = "tools"
    p.steady_clearing[NATIVE] = 0
    # a session that ends on a clearing, then a new one, not yet over the trigger, up to its first: that is normal
    for n in (24, 14, 24, 14):
        call(p, "POST", "/v1/messages", msg(messages=tool_history(n)))
    for n in range(24, 29):
        call(p, "POST", "/v1/messages", msg(messages=tool_history(n)))
    assert kept == [3, 3, 3, 3] + [3, 3, 6, 7, 8]


def clearings(edits: list[dict[str, Any]], own: int, result: int) -> int:
    """How often Anthropic's API clears in a session (its rule, asked with count_tokens, 2026-12): it replays the
    conversation, clears all but `keep` results where the prompt passes the trigger, and then leaves that part alone.
    `own`: tokens the model wrote itself, never cleared. `result`: tokens of each tool result. One edit per turn."""
    times = cleared = 0
    for turn, edit in enumerate(edits, 1):
        more = turn - edit["keep"]["value"] - cleared
        if own + (turn - cleared) * result > edit["trigger"]["value"] and more > 0 \
                and more * result >= edit.get("clear_at_least", {"value": 0})["value"]:
            times, cleared = times + 1, cleared + more
    return times


@pytest.mark.usefixtures("default_steps")
def test_a_clearing_has_to_be_worth_a_new_cache() -> None:
    def session(model: str, own: int, **known: bool) -> int:
        edits = [cp.context_management_for({"model": model, "messages": tool_history(n)}, "tools", True, **known)
                 for n in range(4, 60)]
        return clearings([{"keep": {"value": 99}, "trigger": {"value": 1}}] * 3 + [e["edits"][0] for e in edits if e],
                         own, 1500)

    # 98,000 tokens of its own code and small tool results: without the minimum one clearing on each of 50 turns
    assert session("claude-sonnet-5.6", 98000, minimum=False) > 50
    assert session("claude-sonnet-5.6", 98000) == 1
    # Haiku costs five times as much above the trigger: there each clearing pays
    assert session("claude-haiku-5.5", 98000) > 50


def test_server_that_does_not_know_the_minimum(base: str) -> None:
    p = start_proxy(base)
    p.context_edit = "tools"
    STATE["script"], mark = ["no-minimum"], len(STATE["seen"])
    for _ in range(2):
        assert call(p, "POST", "/v1/messages", msg(messages=tool_history(13)))[0] == 200
    edits = [(x[1].get("context_management") or {"edits": [None]})["edits"][0] for x in seen_since(mark)]
    # refused, then as the client wrote it; from the next request on the edit goes without the minimum
    assert [e and "clear_at_least" in e for e in edits] == [True, None, False]


@pytest.mark.parametrize("misses", [0, 1])
def test_two_answers_that_end_at_the_same_moment(misses: int) -> None:
    """Another request forgets the model between the look and the count: that must not break off this answer."""

    class ForgottenMeanwhile(dict[str, int]):
        def __contains__(self, model: object) -> bool:
            there = super().__contains__(model)
            self.pop(str(model), None)
            return there

    handler: Any = object.__new__(cp.Handler)
    handler.server = SimpleNamespace(steady_clearing=ForgottenMeanwhile({"m": misses}))
    handler._asked_to_clear = 5
    answer = {"context_management": {"applied_edits": [{"cleared_tool_uses": 5, "cleared_input_tokens": 9}]}}
    log: dict[str, Any] = {"model": "m"}
    handler._note_edits(answer, log)
    assert log["cleared_input_tokens"] == 9


@pytest.mark.parametrize(
    ("mode", "model", "edits"),
    [
        ("auto", "claude-haiku-5.5", 1),
        ("auto", "claude-haiku-4.5", 1),
        ("auto", "claude-sonnet-5.6", 0),
        ("auto", "claude-opus-5.6", 0),
        ("tools", "claude-sonnet-5.6", 1),
        ("off", "claude-haiku-5.5", 0),
    ],
)
def test_by_default_only_haiku_is_edited(base: str, mode: str, model: str, edits: int) -> None:
    """On Sonnet and Opus a clearing costs more than it saves: it writes the prompt to the cache again."""
    STATE["models"] = [{**helpers.MODELS[0], "id": model}]
    p = start_proxy(base)
    p.context_edit = mode
    assert call(p, "POST", "/v1/messages", msg(model, messages=tool_history(25)))[0] == 200
    sent = STATE["seen"][-1][1].get("context_management", {"edits": []})
    assert len(sent["edits"]) == edits


def test_the_default_is_auto(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("COPILOT_PROXY_CONTEXT_EDIT", raising=False)
    assert cp.build_parser().parse_args(["start"]).context_edit == "auto"
