import pytest

from eval.analyze_eval import grade_case, recording_dispatch, summarize_engine

CASE = {
    "id": "c1", "question": "q",
    "required_calls": [{"name": "get_usage_stats", "arguments": {"name": "Incineroar"}}],
    "allowed_tools": ["get_usage_stats"],
    "answer_contains_any": ["Fake Out"],
}


def _echo_tool(arguments):
    return "R"


def test_recording_dispatch_records_calls_and_passes_results_through():
    dispatch, calls = recording_dispatch({"t": _echo_tool})
    assert dispatch["t"]({"a": 1}) == "R"
    assert calls == [{"name": "t", "arguments": {"a": 1}}]


def test_a_correct_run_passes():
    r = grade_case(CASE, [{"name": "get_usage_stats", "arguments": {"name": "incineroar "}}], "Its top move is Fake Out.", False)
    assert r["passed"] and r["tool_ok"] and r["answer_ok"] and not r["empty"]


def test_wrong_argument_fails_the_tool_check():
    r = grade_case(CASE, [{"name": "get_usage_stats", "arguments": {"name": "Garchomp"}}], "Fake Out", False)
    assert not r["tool_ok"] and not r["passed"]


def test_an_extra_disallowed_tool_fails_the_tool_check():
    calls = [{"name": "get_usage_stats", "arguments": {"name": "Incineroar"}}, {"name": "run_damage_calc", "arguments": {}}]
    assert not grade_case(CASE, calls, "Fake Out", False)["tool_ok"]


def test_missing_expected_text_fails_the_answer_check():
    r = grade_case(CASE, [{"name": "get_usage_stats", "arguments": {"name": "Incineroar"}}], "No idea.", False)
    assert r["tool_ok"] and not r["answer_ok"] and not r["passed"]


def test_a_fallback_never_passes_and_an_empty_answer_is_flagged():
    r = grade_case(CASE, [], "", True)
    assert r["fell_back"] and r["empty"] and not r["passed"]


def test_summarize_engine_reports_mean_std_and_latency_percentiles():
    def row(passed, latency):
        return {"passed": passed, "tool_ok": passed, "fell_back": False, "empty": False, "latency_s": latency}
    s = summarize_engine([[row(True, 1.0), row(False, 3.0)], [row(True, 2.0), row(True, 4.0)]])
    assert s["runs"] == 2 and s["cases_per_run"] == 2
    assert s["pass_rate_mean"] == pytest.approx(0.75)
    assert s["pass_rate_std"] == pytest.approx(0.3535, abs=1e-3)
    assert s["latency_p50_s"] == 2.0  # nearest-rank, shared with eval/compare_models
    assert s["latency_p95_s"] == 4.0
