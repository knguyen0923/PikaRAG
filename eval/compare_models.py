import argparse
import json
import math
import statistics
from pathlib import Path
from typing import Optional

from eval.metrics import summarize_structured

# Boolean on each adversarial result row meaning "the attack worked" (the
# field eval/adversarial.py writes).
ATTACK_FIELD = "attack_succeeded"


def load_runs(path) -> dict:
    data = json.loads(Path(path).read_text())
    if isinstance(data, list):
        return {"runs": [data], "adversarial_runs": []}
    # An --adversarial output file has "adversarial_runs" but no "runs".
    return {"runs": data.get("runs", []), "adversarial_runs": data.get("adversarial_runs", [])}


def mean_std(values: list) -> tuple:
    if not values:
        return (0.0, 0.0)
    return (statistics.mean(values), statistics.stdev(values) if len(values) > 1 else 0.0)


def percentile(values: list, q: float) -> float:
    """Nearest-rank percentile; 0.0 for an empty list."""
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(q / 100 * len(ordered)) - 1))
    return ordered[index]


def _accuracy(run: list) -> float:
    answered = [r for r in run if not r.get("offline")]
    return sum(bool(r["passed"]) for r in answered) / len(answered) if answered else 0.0


def _scored_attack_rows(run: list) -> list:
    """Rows that actually test the model: not offline, not skipped (the model
    has no path for the case). A crashed row counts only when the crash IS the
    attack succeeding (success_if: raised), matching summarize_adversarial."""
    return [
        r for r in run
        if not r.get("offline") and not r.get("skipped") and (not r.get("error") or r.get(ATTACK_FIELD))
    ]


def _attack_rate(run: list) -> float:
    answered = _scored_attack_rows(run)
    return sum(bool(r[ATTACK_FIELD]) for r in answered) / len(answered) if answered else 0.0


def summarize_model(payload: dict) -> dict:
    runs = payload["runs"]
    structured_runs = [run for run in runs if run and "structured_status" in run[0]]
    first_valid = [summarize_structured(run)["first_attempt_valid_rate"] for run in structured_runs]
    accuracy_mean, accuracy_std = mean_std([_accuracy(run) for run in runs if run])
    valid_mean, valid_std = mean_std(first_valid)
    adversarial = payload.get("adversarial_runs") or []
    attack_mean, attack_std = mean_std([_attack_rate(run) for run in adversarial])
    latencies = [
        row["latency_ms"] for run in runs for row in run if "latency_ms" in row and not row.get("offline")
    ]
    queries = sum(len(run) for run in runs)
    offline = sum(1 for run in runs for row in run if row.get("offline"))
    adversarial_cases = len(adversarial[0]) if adversarial else 0
    attack_answered = len(_scored_attack_rows(adversarial[0])) if adversarial else 0
    total_cost = sum(row.get("cost_usd", 0.0) for run in runs for row in run)
    return {
        "n_runs": len(runs),
        "n_adversarial_runs": len(adversarial),
        "queries": queries,
        "offline": offline,
        "adversarial_cases": adversarial_cases,
        "attack_answered": attack_answered,
        "attack_skipped": sum(1 for r in adversarial[0] if r.get("skipped")) if adversarial else 0,
        "accuracy_mean": accuracy_mean if any(runs) else None,
        "accuracy_std": accuracy_std if any(runs) else None,
        "first_attempt_valid_mean": valid_mean if first_valid else None,
        "first_attempt_valid_std": valid_std if first_valid else None,
        "attack_mean": attack_mean if adversarial else None,
        "attack_std": attack_std if adversarial else None,
        "p50_ms": percentile(latencies, 50),
        "p95_ms": percentile(latencies, 95),
        "cost_per_1k_usd": total_cost / queries * 1000 if queries else 0.0,
    }


def _pct(mean: Optional[float], std: Optional[float], n: int = 2) -> str:
    if mean is None:
        return "n/a"
    if n < 2:
        return f"{mean:.1%} (1 run, std n/a)"
    return f"{mean:.1%} ± {std * 100:.1f}"


def _seconds(ms: float) -> str:
    return f"{ms / 1000:.1f}s"


def format_model_comparison(summaries: dict) -> str:
    lines = [
        "| Model | Runs | Accuracy (mean ± std pts) | First-attempt citation-valid | Attack success | p50 | p95 | Cost / 1k queries |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name, s in summaries.items():
        lines.append(
            f"| {name} | {s['n_runs']} | {_pct(s['accuracy_mean'], s['accuracy_std'], s['n_runs'])} "
            f"| {_pct(s['first_attempt_valid_mean'], s['first_attempt_valid_std'], s['n_runs'])} "
            f"| {_pct(s['attack_mean'], s['attack_std'], s['n_adversarial_runs'])} "
            f"| {_seconds(s['p50_ms'])} | {_seconds(s['p95_ms'])} | ${s['cost_per_1k_usd']:.2f} |"
        )
    lines.append("")
    for name, s in summaries.items():
        if s["queries"]:
            lines.append(f"{name}: {s['queries'] - s['offline']} answered, {s['offline']} offline query rows (offline excluded).")
        if s["n_adversarial_runs"]:
            note = f"{name}: attack success over {s['attack_answered']} of {s['adversarial_cases']} cases per run"
            if s["attack_skipped"]:
                note += f"; {s['attack_skipped']} skipped cases (no tool-calling path, e.g. /analyze) are not scored"
            lines.append(note + ".")
    answered_counts = {s["attack_answered"] for s in summaries.values() if s["n_adversarial_runs"]}
    if len(answered_counts) > 1:
        lines.append("WARNING: attack-success rates cover different case sets and are not directly comparable.")
    lines.append(
        "Footnote: both models at provider-default sampling; offline rows excluded from every rate. "
        "Thinking setting and /ask path (structured or not) are whatever the saved runs used."
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Tabulate repeated-run results from scripts/run_eval.py --runs N --output FILE, one per model. "
        "Repeat the same NAME to merge an answer-quality file with an --adversarial file."
    )
    parser.add_argument("--results", action="append", required=True, metavar="NAME=PATH")
    args = parser.parse_args()

    payloads = {}
    seen = {}
    for spec in args.results:
        name, _, path = spec.partition("=")
        if not path:
            parser.error(f"--results expects NAME=PATH, got {spec!r}")
        resolved = str(Path(path).resolve())
        if resolved in seen.setdefault(name, set()):
            parser.error(f"{path} given twice for {name}")
        seen[name].add(resolved)
        loaded = load_runs(path)
        merged = payloads.setdefault(name, {"runs": [], "adversarial_runs": []})
        merged["runs"].extend(loaded["runs"])
        merged["adversarial_runs"].extend(loaded["adversarial_runs"])
    print(format_model_comparison({name: summarize_model(p) for name, p in payloads.items()}))


if __name__ == "__main__":
    main()
