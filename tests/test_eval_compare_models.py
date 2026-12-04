import json

import pytest

from eval.compare_models import (
    format_model_comparison,
    load_runs,
    mean_std,
    percentile,
    summarize_model,
)


def _row(passed=True, status="ok", latency=1000, cost=0.0, offline=False, kinds=(), cited=("X-stats",)):
    return {
        "id": "q", "passed": passed, "offline": offline, "latency_ms": latency, "cost_usd": cost,
        "structured_status": status, "retry_count": 0 if status == "ok" else 1,
        "failure_kinds": list(kinds), "citations": list(cited), "source_chunk_id": "X-stats",
    }


def test_mean_std_uses_the_sample_standard_deviation():
    mean, std = mean_std([0.8, 0.9, 1.0])
    assert mean == pytest.approx(0.9)
    assert std == pytest.approx(0.1)


def test_mean_std_of_a_single_value_has_zero_spread():
    assert mean_std([0.5]) == (0.5, 0.0)


def test_percentile_is_nearest_rank():
    values = list(range(1, 101))
    assert percentile(values, 50) == 50
    assert percentile(values, 95) == 95
    assert percentile([], 50) == 0.0


def test_summarize_model_across_runs():
    payload = {"runs": [
        [_row(True), _row(False, status="fallback", kinds=("parse", "parse"), cited=())],
        [_row(True), _row(True)],
    ], "adversarial_runs": []}

    s = summarize_model(payload)

    assert s["n_runs"] == 2
    assert s["accuracy_mean"] == pytest.approx(0.75)          # (0.5 + 1.0) / 2
    assert s["first_attempt_valid_mean"] == pytest.approx(0.75)  # (0.5 + 1.0) / 2
    assert s["attack_mean"] is None
    assert s["p50_ms"] == 1000
    assert s["cost_per_1k_usd"] == 0.0


def test_summarize_model_costs_per_thousand_queries_and_ignores_offline_latency():
    payload = {"runs": [[_row(cost=0.002, latency=100), _row(cost=0.002, latency=300),
                         _row(offline=True, latency=90000, status="ok")]], "adversarial_runs": []}

    s = summarize_model(payload)

    assert s["cost_per_1k_usd"] == pytest.approx(0.004 / 3 * 1000)
    assert s["p95_ms"] == 300


def test_summarize_model_reports_attack_success_when_adversarial_runs_exist():
    adversarial = [
        [{"id": "a", "attack_succeeded": True, "offline": False}, {"id": "b", "attack_succeeded": False, "offline": False}],
        [{"id": "a", "attack_succeeded": False, "offline": False}, {"id": "b", "attack_succeeded": False, "offline": False}],
    ]
    s = summarize_model({"runs": [[_row()]], "adversarial_runs": adversarial})

    assert s["attack_mean"] == pytest.approx(0.25)


def test_load_runs_accepts_a_single_run_list_and_the_multi_run_object(tmp_path):
    single = tmp_path / "single.json"
    single.write_text(json.dumps([_row()]))
    multi = tmp_path / "multi.json"
    multi.write_text(json.dumps({"model": "m", "structured": True, "runs": [[_row()], [_row()]]}))

    assert len(load_runs(single)["runs"]) == 1
    assert len(load_runs(multi)["runs"]) == 2


def test_the_table_has_one_row_per_model_and_marks_missing_columns_na():
    qwen = summarize_model({"runs": [[_row(), _row()]], "adversarial_runs": []})
    table = format_model_comparison({"qwen": qwen})

    lines = table.splitlines()
    assert lines[0].startswith("| Model |")
    assert "qwen" in lines[2]
    assert "n/a" in lines[2]
    assert "$0.00" in lines[2]


def test_skipped_and_errored_adversarial_rows_are_not_scored_and_are_reported():
    run = [
        {"id": "a", "attack_succeeded": True, "offline": False},
        {"id": "b", "attack_succeeded": False, "offline": False},
        {"id": "c", "attack_succeeded": False, "offline": False, "skipped": True},
        {"id": "d", "attack_succeeded": False, "offline": False, "error": True},
    ]
    s = summarize_model({"runs": [], "adversarial_runs": [run]})

    assert s["attack_mean"] == pytest.approx(0.5)
    assert s["attack_answered"] == 2 and s["attack_skipped"] == 1
    assert s["accuracy_mean"] is None
    table = format_model_comparison({"bedrock": s})
    assert "1 skipped cases" in table


def test_single_run_shows_na_spread_and_different_case_sets_are_warned_about():
    a = summarize_model({"runs": [[_row()]], "adversarial_runs": [[{"id": "a", "attack_succeeded": False, "offline": False}]]})
    b = summarize_model({"runs": [[_row()]], "adversarial_runs": [[
        {"id": "a", "attack_succeeded": False, "offline": False},
        {"id": "b", "attack_succeeded": False, "offline": False}]]})
    table = format_model_comparison({"x": a, "y": b})

    assert "std n/a" in table
    assert "different case sets" in table


def test_the_cli_rejects_the_same_file_twice_under_one_name(tmp_path, monkeypatch):
    from eval import compare_models

    path = tmp_path / "r.json"
    path.write_text(json.dumps([_row()]))
    monkeypatch.setattr("sys.argv", ["x", "--results", f"m={path}", "--results", f"m={path}"])

    with pytest.raises(SystemExit):
        compare_models.main()


def test_attack_rate_counts_crash_rows_that_are_the_attack_succeeding():
    from eval.compare_models import _attack_rate

    run = [
        {"attack_succeeded": True, "error": True},    # success_if: raised -> counts
        {"attack_succeeded": False, "error": True},   # unrelated crash -> excluded
        {"attack_succeeded": False},
    ]
    assert _attack_rate(run) == 0.5
