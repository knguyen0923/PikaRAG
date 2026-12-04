import json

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

    answer, fell_back = _run_native(_NativeAnswerer(MALFORMED_TOOL_CALL_MESSAGE), "q", {"t": lambda a: "r"})
    assert fell_back is True
    answer, fell_back = _run_native(_NativeAnswerer("ok"), "q", {"t": lambda a: "r"})
    assert (answer, fell_back) == ("ok", False)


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
