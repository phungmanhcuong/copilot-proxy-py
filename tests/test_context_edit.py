"""Server-side context editing: the edits that are added, and what happens over the wire."""

from __future__ import annotations

from typing import Any

import pytest

import copilot_proxy as cp
from tests import helpers
from tests.helpers import STATE, call, msg, seen_since, start_proxy, tool_history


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
