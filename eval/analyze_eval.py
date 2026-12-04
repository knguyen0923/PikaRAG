"""Engine-neutral grading for the /analyze tool-use eval (Phase 5).

Pure Python, no LangGraph import, so it runs and is unit-tested on CI's
Python 3.9. scripts/compare_analyze_engines.py supplies the live engines."""
import statistics
from typing import Callable, Dict, List, Tuple


def recording_dispatch(tool_dispatch: Dict[str, Callable[[dict], str]]) -> Tuple[dict, list]:
    """Wrap every tool so each call is appended to the returned list as
    {"name", "arguments"}; the wrapped tools behave identically."""
    calls: list = []

    def wrap(name: str, fn: Callable[[dict], str]) -> Callable[[dict], str]:
        def recorded(arguments: dict) -> str:
            calls.append({"name": name, "arguments": arguments})
            return fn(arguments)

        return recorded

    return {name: wrap(name, fn) for name, fn in tool_dispatch.items()}, calls


def _args_match(expected: dict, actual: dict) -> bool:
    return all(str(actual.get(k, "")).strip().lower() == str(v).strip().lower() for k, v in expected.items())


def grade_case(case: dict, tool_calls: List[dict], answer: str, fell_back: bool) -> dict:
    """Grade one run of one case.

    tool_ok: every required call was made (with the expected argument subset,
    case-insensitively) and no tool outside allowed_tools was called.
    answer_ok: the answer contains at least one answer_contains_any string
    (case-insensitive). passed needs both and no fallback."""
    called = {c["name"] for c in tool_calls}
    required_ok = all(
        any(c["name"] == req["name"] and _args_match(req.get("arguments", {}), c["arguments"]) for c in tool_calls)
        for req in case["required_calls"]
    )
    tool_ok = required_ok and called <= set(case["allowed_tools"])
    lowered = answer.lower()
    answer_ok = any(s.lower() in lowered for s in case["answer_contains_any"])
    return {
        "id": case["id"],
        "tool_ok": tool_ok,
        "answer_ok": answer_ok,
        "fell_back": fell_back,
        "empty": not answer.strip(),
        "passed": tool_ok and answer_ok and not fell_back,
    }


def _percentile(values: List[float], pct: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(pct * (len(ordered) - 1)))))
    return ordered[index]


def summarize_engine(runs: List[List[dict]]) -> dict:
    """`runs` is a list of runs, each a list of per-case result dicts (from
    grade_case plus a "latency_s" key). Returns mean +/- stdev pass rate across
    runs and pooled rates/latencies."""
    if not runs or any(not run for run in runs):
        raise ValueError("summarize_engine needs at least one run and at least one case per run")
    run_rates = [sum(r["passed"] for r in run) / len(run) for run in runs]
    flat = [r for run in runs for r in run]
    latencies = [r["latency_s"] for r in flat]
    n = len(flat)
    return {
        "runs": len(runs),
        "cases_per_run": len(runs[0]),
        "pass_rate_mean": statistics.mean(run_rates),
        "pass_rate_std": statistics.stdev(run_rates) if len(run_rates) > 1 else 0.0,
        "tool_ok_rate": sum(r["tool_ok"] for r in flat) / n,
        "fallback_rate": sum(r["fell_back"] for r in flat) / n,
        "empty_answer_rate": sum(r["empty"] for r in flat) / n,
        "retried_rate": sum(bool(r.get("retried", False)) for r in flat) / n,
        "latency_p50_s": _percentile(latencies, 0.5),
        "latency_p95_s": _percentile(latencies, 0.95),
    }
