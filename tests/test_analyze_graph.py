import pytest

pytest.importorskip("langgraph")

from bot.analyze_graph import run_analyze_graph  # noqa: E402
from rag.answer import OFFLINE_MESSAGE  # noqa: E402

TOOLS = [{"type": "function", "function": {"name": "t", "parameters": {}}}]


class _Scripted:
    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = []

    def chat_step(self, messages, tools=None):
        self.calls.append({"messages": [dict(m) for m in messages], "tools": tools})
        return self._replies.pop(0)


def _call(name="t", arguments=None):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"function": {"name": name, "arguments": arguments if arguments is not None else {}}}]}


def _final(text):
    return {"role": "assistant", "content": text}


def _fb():
    return "FALLBACK"


def _ok_tool(args):
    return "r"


def test_plain_answer_when_the_model_calls_no_tool():
    a = _Scripted([_final("hello")])
    assert run_analyze_graph(a, "q", TOOLS, {}, _fb) == "hello"
    assert a.calls[0]["messages"][0]["role"] == "system" and a.calls[0]["messages"][-1]["content"] == "q"


def test_tool_result_is_fed_back_then_the_final_answer_is_returned():
    a = _Scripted([_call(arguments={"x": 1}), _final("done")])
    seen = []

    def tool(args):
        seen.append(args)
        return "RESULT"

    assert run_analyze_graph(a, "q", TOOLS, {"t": tool}, _fb) == "done"
    assert seen == [{"x": 1}]
    assert a.calls[1]["messages"][-1] == {"role": "tool", "content": "RESULT"}


def test_string_arguments_are_json_decoded():
    a = _Scripted([_call(arguments='{"x": 2}'), _final("ok")])
    seen = []

    def tool(args):
        seen.append(args)
        return "r"

    run_analyze_graph(a, "q", TOOLS, {"t": tool}, _fb)
    assert seen == [{"x": 2}]


@pytest.mark.parametrize("bad", [
    {"role": "assistant", "content": "", "tool_calls": ["nope"]},
    _call(name="unknown"),
    _call(arguments="not json"),
    _call(arguments=[1, 2]),
])
def test_malformed_tool_calls_go_to_the_fallback(bad):
    a = _Scripted([bad])
    assert run_analyze_graph(a, "q", TOOLS, {"t": _ok_tool}, _fb) == "FALLBACK"


def test_a_tool_that_raises_value_error_goes_to_the_fallback():
    def tool(args):
        raise ValueError("bad range")  # what Phase 2's ToolArgumentError is

    a = _Scripted([_call()])
    assert run_analyze_graph(a, "q", TOOLS, {"t": tool}, _fb) == "FALLBACK"


def test_round_cap_forces_a_final_answer_without_tools():
    a = _Scripted([_call(), _call(), _final("best effort")])
    result = run_analyze_graph(a, "q", TOOLS, {"t": _ok_tool}, _fb, max_rounds=2)
    assert result == "best effort"
    assert a.calls[-1]["tools"] is None
    assert a.calls[-1]["messages"][-1]["role"] == "user"


def test_offline_is_returned_as_is():
    assert run_analyze_graph(_Scripted([None]), "q", TOOLS, {}, _fb) == OFFLINE_MESSAGE


def test_an_empty_answer_is_retried_once_then_accepted():
    a = _Scripted([_final(""), _final("second try")])
    assert run_analyze_graph(a, "q", TOOLS, {}, _fb) == "second try"
    assert "empty" in a.calls[1]["messages"][-1]["content"].lower()


def test_a_second_empty_answer_is_returned_not_looped():
    a = _Scripted([_final(""), _final("  ")])
    assert run_analyze_graph(a, "q", TOOLS, {}, _fb) == "  "
    assert len(a.calls) == 2


def test_history_sits_between_the_system_prompt_and_the_question():
    a = _Scripted([_final("x")])
    run_analyze_graph(a, "q", TOOLS, {}, _fb, history=[{"role": "user", "content": "earlier"}])
    assert [m["content"] for m in a.calls[0]["messages"][1:]] == ["earlier", "q"]


def test_retry_after_the_round_cap_stays_tool_free_and_calls_are_bounded():
    a = _Scripted([_call(), _call(), _final(""), _final("late")])
    result = run_analyze_graph(a, "q", TOOLS, {"t": _ok_tool}, _fb, max_rounds=2)
    assert result == "late"
    assert len(a.calls) <= 2 + 2
    assert a.calls[-1]["tools"] is None and a.calls[-2]["tools"] is None


def test_none_content_is_treated_as_empty_and_does_not_loop():
    a = _Scripted([{"role": "assistant", "content": None}, {"role": "assistant", "content": None}])
    assert run_analyze_graph(a, "q", TOOLS, {}, _fb) == ""
    assert len(a.calls) == 2


def test_none_content_from_force_final_is_safe():
    a = _Scripted([_call(), {"role": "assistant", "content": None}, _final("ok")])
    assert run_analyze_graph(a, "q", TOOLS, {"t": _ok_tool}, _fb, max_rounds=1) == "ok"


def test_guarded_system_prompt_reaches_the_first_message():
    from rag.answer import OllamaAnswerer
    from rag.guardrails import GUARD_RULE

    guarded = OllamaAnswerer(host="x", model="m", timeout=1, guarded=True)
    sent = []
    guarded.chat_step = lambda messages, tools=None: sent.append(messages[0]["content"]) or _final("hi")
    run_analyze_graph(guarded, "q", TOOLS, {}, _fb, system_prompt=guarded.tools_system_prompt())
    assert GUARD_RULE in sent[0]
