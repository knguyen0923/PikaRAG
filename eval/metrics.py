import math


def recall_at_k(index, golden_entries: list[dict], n_results: int = 5) -> float:
    if not golden_entries:
        raise ValueError("recall_at_k requires at least one golden entry")

    hits = 0
    for entry in golden_entries:
        results = index.query(entry["question"], n_results=n_results)
        found_ids = {result["id"] for result in results}
        if entry["source_chunk_id"] in found_ids:
            hits += 1

    return hits / len(golden_entries)


def percentile(values: list, q: float) -> float:
    """Nearest-rank percentile (q in 0-100); 0.0 for an empty list. The one
    percentile every report uses, so p50/p95 agree across tools."""
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(q / 100 * len(ordered)) - 1))
    return ordered[index]


def _rate(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def _first_failure_kind(result: dict):
    kinds = result["failure_kinds"]
    return kinds[0] if kinds else None


def summarize_structured(results: list) -> dict:
    """Aggregate structured-output validity over eval result rows.

    Definitions (so the reported numbers are reproducible):
    - schema_valid_rate: share whose FIRST attempt was not a parse/schema failure.
    - citation_valid_rate: among first attempts that were schema-valid, the
      share with valid citations (i.e. no failure at all on attempt one).
    - first_attempt_valid_rate: share with structured_status == "ok" -- the
      headline, unaided number.
    - final_valid_rate: share with status "ok" or "retried_ok".
    - retry_rate: share with retry_count > 0; fallback_rate: share that fell back.
    - source_hit_rate: share whose cited IDs include the golden entry's
      source_chunk_id (grounding, not just validity).
    Offline questions are excluded from every denominator and counted
    separately."""
    answered = [r for r in results if not r.get("offline")]
    schema_valid = [r for r in answered if _first_failure_kind(r) not in ("parse", "schema")]
    n = len(answered)
    return {
        "answered": n,
        "offline": len(results) - n,
        "first_attempt_valid_rate": _rate(sum(r["structured_status"] == "ok" for r in answered), n),
        "final_valid_rate": _rate(sum(r["structured_status"] in ("ok", "retried_ok") for r in answered), n),
        "retry_rate": _rate(sum(r["retry_count"] > 0 for r in answered), n),
        "fallback_rate": _rate(sum(r["structured_status"] == "fallback" for r in answered), n),
        "schema_valid_rate": _rate(len(schema_valid), n),
        "citation_valid_rate": _rate(
            sum(_first_failure_kind(r) is None for r in schema_valid), len(schema_valid)
        ),
        "source_hit_rate": _rate(
            sum(bool(r.get("source_chunk_id")) and r["source_chunk_id"] in r["citations"] for r in answered), n
        ),
    }
