"""On-demand: run the /analyze tool-use eval on one or both engines against
the live Ollama model. Not run in CI (no Ollama access).

Compares the default (guardrails OFF) configuration only; the GUARDRAILS=1
production setup is not covered.

Usage (needs LLM_HOST; the langgraph engine needs the Python >= 3.10 env):
  PYTHONPATH=. LLM_HOST=localhost:11434 LLM_TIMEOUT=90 \
    python scripts/compare_analyze_engines.py --engines native --runs 3 \
    --output data/eval/results/analyze-native.json
"""
import argparse
import json
import sys
import time
from pathlib import Path
from typing import Callable, Optional

from bot.agentic import TOOLS, build_tool_dispatch
from eval.analyze_eval import grade_case, recording_dispatch, summarize_engine
from rag.answer import MALFORMED_TOOL_CALL_MESSAGE

EMPTY_RETRY_MARKER = "Your last reply was empty"  # mirrors bot.analyze_graph.EMPTY_RETRY_PROMPT

ANALYZE_SET_PATH = Path("data/eval/analyze_set.json")


def _run_native(answerer, question, dispatch):
    answer = answerer.answer_with_tools(question, TOOLS, dispatch)
    return answer, answer == MALFORMED_TOOL_CALL_MESSAGE, False


class _RetryWatcher:
    """Proxy that notes whether the graph's empty-answer retry fired."""

    def __init__(self, answerer):
        self._answerer = answerer
        self.retried = False

    def chat_step(self, messages, tools=None):
        if messages and EMPTY_RETRY_MARKER in str(messages[-1].get("content", "")):
            self.retried = True
        return self._answerer.chat_step(messages, tools=tools)

    def __getattr__(self, name):
        return getattr(self._answerer, name)


def _run_langgraph(answerer, question, dispatch):
    from bot.analyze_graph import run_analyze_graph  # needs Python >= 3.10 + langgraph

    fell_back = []

    def fallback() -> str:
        # Same text the native loop returns for a malformed call, so empty-answer
        # rates are comparable (the real fallback is a plain-RAG answer in both).
        fell_back.append(True)
        return MALFORMED_TOOL_CALL_MESSAGE

    watcher = _RetryWatcher(answerer)
    answer = run_analyze_graph(watcher, question, TOOLS, dispatch, fallback)
    return answer, bool(fell_back), watcher.retried


ENGINES = {"native": _run_native, "langgraph": _run_langgraph}


def run_comparison(
    engines: list,
    runs: int,
    cases: list,
    answerer,
    make_dispatch: Callable[[], dict],
    runners: Optional[dict] = None,
    log: Callable[[str], None] = print,
) -> dict:
    """Run every case `runs` times on each engine; return
    {engine: {"summary": ..., "runs": [[row, ...], ...]}}."""
    runners = runners or ENGINES
    raw = {}
    if cases:
        # One untimed warm-up per engine (model load, lazy imports) so the
        # first timed case isn't charged for it.
        for engine in engines:
            runners[engine](answerer, cases[0]["question"], recording_dispatch(make_dispatch())[0])
    for engine in engines:
        all_runs = []
        for run_index in range(runs):
            rows = []
            for case in cases:
                dispatch, calls = recording_dispatch(make_dispatch())
                start = time.monotonic()
                answer, fell_back, retried = runners[engine](answerer, case["question"], dispatch)
                latency = time.monotonic() - start
                row = grade_case(case, calls, answer, fell_back)
                row.update({"latency_s": latency, "answer": answer, "run": run_index, "retried": retried})
                rows.append(row)
                log(f"[{engine} run {run_index + 1}/{runs}] {case['id']}: "
                    f"{'PASS' if row['passed'] else 'FAIL'} ({latency:.1f}s)")
            all_runs.append(rows)
        raw[engine] = {"summary": summarize_engine(all_runs), "runs": all_runs}
    return raw


def main(argv: Optional[list] = None) -> None:
    # Loaded here so importing this module needs no data files or Discord setup.
    from bot.main import _build_answerer, _load_items, _load_moves, _load_records, _load_usage

    if "langgraph" in (argv if argv is not None else sys.argv):
        import bot.analyze_graph  # noqa: F401  (import cost stays out of the timed loop)

    parser = argparse.ArgumentParser()
    parser.add_argument("--engines", nargs="+", choices=sorted(ENGINES), default=["native"])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--limit", type=int, default=None, help="only the first N cases (smoke test)")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    cases = json.loads(ANALYZE_SET_PATH.read_text())[: args.limit]
    records, moves, items, usage = _load_records(), _load_moves(), _load_items(), _load_usage()
    answerer = _build_answerer()

    def make_dispatch() -> dict:
        return build_tool_dispatch(records, moves, items, usage, user_id=0)

    raw = run_comparison(args.engines, args.runs, cases, answerer, make_dispatch)

    for engine, data in raw.items():
        print(f"\n{engine}:")
        for key, value in data["summary"].items():
            print(f"  {key}: {value:.3f}" if isinstance(value, float) else f"  {key}: {value}")

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(raw, indent=2) + "\n")
        print(f"\nWrote {args.output}")


if __name__ == "__main__":
    main()
