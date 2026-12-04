import json
import sys

from scripts.compare_analyze_engines import ANALYZE_SET_PATH, ENGINES, _run_native, run_comparison


class _NativeAnswerer:
    def __init__(self, answer):
        self._answer = answer

    def answer_with_tools(self, question, tools, dispatch, history=None):
        dispatch["t"]({"x": 1})
        return self._answer


def _case():
    return {
        "id": "c1",
        "question": "q",
        "required_calls": [{"name": "t", "arguments": {"x": 1}}],
        "allowed_tools": ["t"],
        "answer_contains_any": ["ok"],
    }


def test_engine_registry_has_both_engines():
    assert set(ENGINES) == {"native", "langgraph"}


def test_run_native_flags_the_malformed_sentinel_as_a_fallback():
    from rag.answer import MALFORMED_TOOL_CALL_MESSAGE

    answer, fell_back, retried = _run_native(_NativeAnswerer(MALFORMED_TOOL_CALL_MESSAGE), "q", {"t": lambda a: "r"})
    assert fell_back is True
    answer, fell_back, retried = _run_native(_NativeAnswerer("ok"), "q", {"t": lambda a: "r"})
    assert (answer, fell_back, retried) == ("ok", False, False)


def test_run_comparison_grades_records_and_summarizes():
    logs = []
    raw = run_comparison(
        ["native"], 2, [_case()], _NativeAnswerer("ok"),
        make_dispatch=lambda: {"t": lambda a: "r"},
        runners={"native": _run_native}, log=logs.append,
    )
    runs = raw["native"]["runs"]
    assert len(runs) == 2 and all(len(rows) == 1 for rows in runs)
    row = runs[0][0]
    assert row["passed"] is True and row["answer"] == "ok" and row["run"] == 0
    assert "latency_s" in row
    assert len(logs) == 2 and "PASS" in logs[0]
    json.dumps(raw)  # results must be serializable for --output


def test_run_comparison_marks_a_wrong_answer_as_failed():
    raw = run_comparison(
        ["native"], 1, [_case()], _NativeAnswerer("nope"),
        make_dispatch=lambda: {"t": lambda a: "r"},
        runners={"native": _run_native}, log=lambda m: None,
    )
    assert raw["native"]["runs"][0][0]["passed"] is False


def test_analyze_set_path_exists():
    assert ANALYZE_SET_PATH.exists()


def test_langgraph_and_native_fallbacks_both_grade_as_non_empty(monkeypatch):
    from rag.answer import MALFORMED_TOOL_CALL_MESSAGE

    def _fake_graph_runner(answerer, question, tools, dispatch, fallback, history=None):
        return fallback()

    import types
    monkeypatch.setitem(sys.modules, "bot.analyze_graph", types.SimpleNamespace(run_analyze_graph=_fake_graph_runner))
    from scripts.compare_analyze_engines import _run_langgraph

    class _Malformed:
        def answer_with_tools(self, question, tools, dispatch, history=None):
            return MALFORMED_TOOL_CALL_MESSAGE

        def chat_step(self, messages, tools=None):
            return None

    raw = run_comparison(
        ["native", "langgraph"], 1, [_case()], _Malformed(),
        make_dispatch=lambda: {"t": lambda a: "r"},
        runners={"native": _run_native, "langgraph": _run_langgraph}, log=lambda m: None,
    )
    native, graph = raw["native"]["runs"][0][0], raw["langgraph"]["runs"][0][0]
    assert native["empty"] is False and graph["empty"] is False
    assert native["fell_back"] is True and graph["fell_back"] is True
    assert graph["retried"] is False


def test_retry_watcher_flags_the_empty_retry():
    from scripts.compare_analyze_engines import _RetryWatcher

    class _A:
        def chat_step(self, messages, tools=None):
            return {"content": "x"}

    w = _RetryWatcher(_A())
    w.chat_step([{"role": "user", "content": "q"}])
    assert w.retried is False
    w.chat_step([{"role": "user", "content": "Your last reply was empty. Answer now"}])
    assert w.retried is True


def test_summarize_engine_rejects_empty_input():
    import pytest

    from eval.analyze_eval import summarize_engine

    with pytest.raises(ValueError):
        summarize_engine([])
    with pytest.raises(ValueError):
        summarize_engine([[]])


def test_empty_retry_marker_matches_the_graph_prompt():
    import pytest

    pytest.importorskip("langgraph")
    from bot.analyze_graph import EMPTY_RETRY_PROMPT
    from scripts.compare_analyze_engines import EMPTY_RETRY_MARKER

    assert EMPTY_RETRY_MARKER in EMPTY_RETRY_PROMPT
