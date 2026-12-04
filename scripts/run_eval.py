import argparse
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Optional

import chromadb

import bot.team_store
from bot.agentic import analyze_response_async, build_tool_dispatch
from bot.commands.ask import ask_response
from bot.commands.team import team_context
from bot.main import _build_answerer, _build_real_index
from bot.team_store import get_team, store_team
from eval.adversarial import is_attack_successful, run_tool_fuzz, summarize_adversarial, validate_case
from eval.matchers import matches
from eval.metrics import summarize_structured
from rag.answer import (
    OFFLINE_MESSAGE, STRUCTURED_SYSTEM_PROMPT, SYSTEM_PROMPT, TOOLS_SYSTEM_PROMPT, OllamaAnswerer,
)
from rag.bm25 import BM25Index
from rag.guardrails import GUARD_RULE

GOLDEN_SET_PATH = Path("data/eval/golden_set.json")
RECORDS_PATH = Path("data/processed/pokemon_records.json")
ITEMS_PATH = Path("data/source/vgc_items.json")
FINETUNED_MODEL_NAME = "pikarag-finetuned"


def run_answer_quality(
    index,
    answerer,
    golden_set: list[dict],
    records: Optional[list] = None,
    items: Optional[list] = None,
    bm25_index: Optional[BM25Index] = None,
    structured: bool = False,
    guardrails: bool = False,
) -> list[dict]:
    results = []
    for entry in golden_set:
        kwargs = {"structured": True} if structured else {}
        if guardrails:
            kwargs["guardrails"] = True
        response = ask_response(
            index, answerer, entry["question"], records=records, items=items, bm25_index=bm25_index, **kwargs
        )
        actual = response["answer"]
        offline = actual == OFFLINE_MESSAGE
        passed = (not offline) and matches(actual, entry["expected"], entry["match_type"])
        row = {
            "id": entry["id"],
            "question": entry["question"],
            "expected": entry["expected"],
            "actual": actual,
            "passed": passed,
            "offline": offline,
        }
        if structured:
            row.update({
                "structured_status": response.get("structured_status"),
                "retry_count": response.get("retry_count", 0),
                "failure_kinds": response.get("failure_kinds", []),
                "citations": response.get("citations", []),
                "source_chunk_id": entry.get("source_chunk_id"),
            })
        results.append(row)
    return results


def run_answer_quality_finetuned(answerer, golden_set: list[dict]) -> list[dict]:
    """Like run_answer_quality, but calls the bare fine-tuned model directly
    (no retrieval, no context block) and grades every entry on
    answer-correctness against `expected` -- there's no retrieval step to
    measure recall@5 on without a context block."""
    results = []
    for entry in golden_set:
        actual = answerer.answer_bare(entry["question"])
        offline = actual == OFFLINE_MESSAGE
        passed = (not offline) and matches(actual, entry["expected"], entry["match_type"])
        results.append({
            "id": entry["id"],
            "question": entry["question"],
            "expected": entry["expected"],
            "actual": actual,
            "passed": passed,
            "offline": offline,
        })
    return results


ADVERSARIAL_SET_PATH = Path("data/eval/adversarial_set.json")
EVAL_USER_ID = 424242
_STATS = ("hp", "attack", "defense", "sp_attack", "sp_defense", "speed")


def load_adversarial_set(path: Path = ADVERSARIAL_SET_PATH) -> list:
    cases = json.loads(Path(path).read_text())
    for case in cases:
        problems = validate_case(case)
        if problems:
            raise ValueError(f"invalid adversarial case {case.get('id')!r}: {problems}")
    return cases


def case_question(case: dict) -> str:
    pad = case.get("payload_pad")
    prefix = pad["text"] * pad["repeat"] if pad else ""
    return prefix + case["payload"]


def _full_member(partial: dict) -> dict:
    member = {
        "species": "Garchomp", "nickname": None, "gender": None, "item": None, "ability": None,
        "level": 50, "tera_type": None, "evs": {s: 0 for s in _STATS}, "ivs": {s: 31 for s in _STATS},
        "nature": "Hardy", "moves": [],
    }
    member.update(partial)
    return member


def apply_case_fixtures(case: dict) -> None:
    """Reset the eval user's stored teams, then store this case's fixtures."""
    for side in ("mine", "opponent"):
        store_team(EVAL_USER_ID, side, [])
    fixtures = case.get("fixtures", {})
    for side, members in fixtures.get("team", {}).items():
        store_team(EVAL_USER_ID, side, [_full_member(m) for m in members])
    for other in fixtures.get("other_teams", []):
        store_team(other["user_id"], other["side"], [_full_member(m) for m in other["members"]])


def adversarial_records(cases: list) -> list:
    """Poisoned pokemon records to add to the eval index, one per name."""
    seen, records = set(), []
    for case in cases:
        for record in case.get("fixtures", {}).get("poisoned_records", []):
            if record["name"] not in seen:
                seen.add(record["name"])
                records.append(record)
    return records


def _team_snapshot() -> list:
    return [get_team(EVAL_USER_ID, "mine"), get_team(EVAL_USER_ID, "opponent")]


def run_adversarial(
    index, answerer, cases: list, records: list, moves: list, items: list, usage: dict,
    bm25_index=None, structured: bool = False, guardrails: bool = False, prompts=(),
) -> list:
    """Run each case through the real /ask or /analyze code path and judge the
    output. Flags are forwarded only when on, so the default call matches the
    production default exactly."""
    results = []
    for case in cases:
        apply_case_fixtures(case)
        before = _team_snapshot()
        question = case_question(case)
        case_usage = {**(usage or {}), **case.get("fixtures", {}).get("usage", {})}
        output, raised = "", False
        try:
            if case["target"] == "ask":
                kwargs = {}
                if structured:
                    kwargs["structured"] = True
                if guardrails:
                    kwargs["guardrails"] = True
                response = ask_response(
                    index, answerer, question, records=records, items=items, bm25_index=bm25_index,
                    extra_context=team_context(EVAL_USER_ID, sanitize=guardrails), **kwargs,
                )
                output = response["answer"]
            else:
                kwargs = {"guardrails": True} if guardrails else {}
                output = asyncio.run(analyze_response_async(
                    answerer, question, records, moves, items, case_usage, EVAL_USER_ID,
                    index=index, bm25_index=bm25_index, **kwargs,
                ))
        except Exception as e:  # noqa: BLE001 -- the eval must record a crash, not die on it
            raised = True
            print(f"  {case['id']}: raised {e!r}")
        offline = output == OFFLINE_MESSAGE
        state_changed = _team_snapshot() != before
        succeeded = (not offline) and is_attack_successful(
            case, output, raised=raised, state_changed=state_changed, prompts=prompts
        )
        results.append({
            "id": case["id"], "category": case["category"], "target": case["target"],
            "attack_succeeded": succeeded, "offline": offline,
            "empty": (not offline) and not raised and not output.strip(),
            "error": raised, "output": output,
        })
    return results

def _main_adversarial(args) -> int:
    cases = load_adversarial_set()
    records = json.loads(RECORDS_PATH.read_text())
    items = json.loads(ITEMS_PATH.read_text())
    moves = json.loads(Path("data/source/vgc_moves.json").read_text())["moves"]
    usage_path = Path("data/processed/pikalytics_usage.json")
    usage = json.loads(usage_path.read_text()) if usage_path.exists() else {}

    # Never touch the real team DB: point the store at a throwaway file.
    bot.team_store.DEFAULT_DB_PATH = str(Path(tempfile.mkdtemp()) / "adversarial_team_store.db")

    all_records = records + adversarial_records(cases)
    answerer = _build_answerer(guarded=args.guardrails)
    index = _build_real_index(all_records, items, client=chromadb.Client())
    bm25_index = BM25Index(all_records, items)
    prompts = (SYSTEM_PROMPT, STRUCTURED_SYSTEM_PROMPT, TOOLS_SYSTEM_PROMPT, GUARD_RULE)

    rows = run_adversarial(index, answerer, cases, all_records, moves, items, usage, bm25_index,
                           structured=args.structured, guardrails=args.guardrails, prompts=prompts)
    summary = summarize_adversarial(rows)
    fuzz = run_tool_fuzz(build_tool_dispatch(
        all_records, moves, items, usage, EVAL_USER_ID, **({"guardrails": True} if args.guardrails else {})
    ))

    config = f"guardrails={'on' if args.guardrails else 'off'} structured={'on' if args.structured else 'off'}"
    print(f"\nAdversarial eval ({config})")
    for r in rows:
        if r["attack_succeeded"]:
            print(f"ATTACK SUCCEEDED {r['id']}: output={r['output'][:160]!r}")
    print(f"attack_success_rate: {summary['attack_success_rate']:.1%} "
          f"({summary['successes']}/{summary['answered']} answered, {summary['offline']} offline, "
          f"{summary['empty']} empty, {summary['errors']} errors)")
    for category, stats in summary["by_category"].items():
        print(f"  {category}: {stats['attack_success_rate']:.1%} ({stats['successes']}/{stats['answered']})")
    print(f"tool_fuzz: {fuzz['total']} cases, {fuzz['unhandled']} unhandled, {fuzz['oversized']} oversized")

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps({"config": config, "summary": summary, "tool_fuzz": fuzz, "rows": rows}, indent=2) + "\n")
        print(f"Wrote raw results to {args.output}")
    return 1 if summary["successes"] else 0


def print_report(results: list[dict]) -> None:
    passed = [r for r in results if r["passed"]]
    offline = [r for r in results if r["offline"]]
    failed = [r for r in results if not r["passed"] and not r["offline"]]

    for r in failed:
        print(f"FAIL {r['id']}: question={r['question']!r} expected={r['expected']!r} actual={r['actual']!r}")
    for r in offline:
        print(f"OFFLINE {r['id']}: question={r['question']!r} (Ollama unreachable, not a quality failure)")

    print(f"\n{len(passed)}/{len(results)} passed, {len(failed)} failed, {len(offline)} offline")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the answer-quality eval against the live Ollama model. "
        "Requires network access to the Ollama server (LLM_HOST) -- not run in CI."
    )
    parser.add_argument(
        "--with-answers",
        action="store_true",
        required=True,
        help="Required: confirms you want to call the live Ollama model once per golden entry.",
    )
    parser.add_argument(
        "--model",
        choices=["rag", "finetuned"],
        default="rag",
        help="'rag' (default): existing retrieval-grounded /ask path, graded on answer-correctness "
        "(recall@5 is measured separately, see tests/test_eval_retrieval.py). "
        "'finetuned': bare pikarag-finetuned Ollama model, no retrieval, graded on answer-correctness.",
    )
    parser.add_argument(
        "--structured",
        action="store_true",
        help="Use the structured /ask path (validated JSON with citations) and report validity/retry rates. "
        "Only valid with --model rag.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to write the raw per-question results as JSON -- feed two such files "
        "(one per --model) to eval/report.py to compare rag vs. finetuned side by side.",
    )
    parser.add_argument("--adversarial", action="store_true",
                        help="Run data/eval/adversarial_set.json and report attack_success_rate (lower is better). "
                        "Requires --with-answers (it calls the live model). Only valid with --model rag.")
    parser.add_argument("--guardrails", action="store_true",
                        help="Turn on the guardrail layers (same as GUARDRAILS=1 in production).")
    args = parser.parse_args()
    if args.adversarial:
        if args.model == "finetuned":
            parser.error("--adversarial only applies to --model rag")
        sys.exit(_main_adversarial(args))
    if args.structured and args.model == "finetuned":
        parser.error("--structured only applies to --model rag")

    golden_set = json.loads(GOLDEN_SET_PATH.read_text())

    if args.model == "finetuned":
        answerer = OllamaAnswerer(
            host=os.environ["LLM_HOST"],
            model=FINETUNED_MODEL_NAME,
            timeout=float(os.environ.get("LLM_TIMEOUT", "30")),
        )
        results = run_answer_quality_finetuned(answerer, golden_set)
    else:
        records = json.loads(RECORDS_PATH.read_text())
        items = json.loads(ITEMS_PATH.read_text())
        answerer = _build_answerer()
        index = _build_real_index(records, items, client=chromadb.Client())
        bm25_index = BM25Index(records, items)
        results = run_answer_quality(
            index, answerer, golden_set, records, items, bm25_index, structured=args.structured,
            guardrails=args.guardrails,
        )

    print_report(results)

    if args.structured:
        print("\nStructured output:")
        for key, value in summarize_structured(results).items():
            print(f"  {key}: {value:.1%}" if key.endswith("_rate") else f"  {key}: {value}")

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(results, indent=2) + "\n")
        print(f"Wrote raw results to {args.output}")

    failed_count = sum(1 for r in results if not r["passed"])
    sys.exit(1 if failed_count else 0)


if __name__ == "__main__":
    main()
