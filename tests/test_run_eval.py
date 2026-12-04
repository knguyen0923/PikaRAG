import pytest

from bot.team_store import get_team
from rag.answer import SYSTEM_PROMPT
from scripts.run_eval import (
    EVAL_USER_ID, estimate_eval_cost, run_adversarial_repeated, adversarial_records, apply_case_fixtures, case_question, print_report,
    run_adversarial, run_answer_quality, run_answer_quality_finetuned,
)
from rag.answer import OFFLINE_MESSAGE


class _FakeIndex:
    def query(self, text, n_results=5, where=None):
        return [
            {
                "id": "Whatever-stats",
                "text": "Some context chunk.",
                "metadata": {"pokemon": "Whatever", "chunk_type": "stats"},
                "distance": 0.3,
            }
        ]


class _FakeAnswerer:
    def __init__(self, answers_by_question):
        self._answers_by_question = answers_by_question

    def answer(self, question, context_block):
        return self._answers_by_question[question]


def test_run_answer_quality_marks_a_matching_answer_as_passed():
    golden_set = [{"id": "q1", "question": "Does Kommo-o learn Close Combat?", "match_type": "exact", "expected": "Yes"}]
    answerer = _FakeAnswerer({"Does Kommo-o learn Close Combat?": "Yes, it does."})

    results = run_answer_quality(_FakeIndex(), answerer, golden_set)

    assert results[0]["passed"] is True
    assert results[0]["offline"] is False


def test_run_answer_quality_marks_a_wrong_answer_as_failed():
    golden_set = [{"id": "q1", "question": "Does Kommo-o learn Close Combat?", "match_type": "exact", "expected": "Yes"}]
    answerer = _FakeAnswerer({"Does Kommo-o learn Close Combat?": "No, it does not."})

    results = run_answer_quality(_FakeIndex(), answerer, golden_set)

    assert results[0]["passed"] is False
    assert results[0]["offline"] is False


def test_run_answer_quality_flags_the_offline_message_as_its_own_category_not_a_wrong_answer():
    golden_set = [{"id": "q1", "question": "Does Kommo-o learn Close Combat?", "match_type": "exact", "expected": "Yes"}]
    answerer = _FakeAnswerer({"Does Kommo-o learn Close Combat?": OFFLINE_MESSAGE})

    results = run_answer_quality(_FakeIndex(), answerer, golden_set)

    assert results[0]["offline"] is True
    assert results[0]["passed"] is False


def test_run_answer_quality_handles_set_and_substring_match_types_too():
    golden_set = [
        {"id": "q1", "question": "abilities?", "match_type": "set", "expected": ["Bulletproof", "Overcoat"]},
        {"id": "q2", "question": "item?", "match_type": "substring", "expected": "boosts move power"},
    ]
    answerer = _FakeAnswerer({
        "abilities?": "Bulletproof and Overcoat.",
        "item?": "This item boosts move power significantly.",
    })

    results = run_answer_quality(_FakeIndex(), answerer, golden_set)

    assert results[0]["passed"] is True
    assert results[1]["passed"] is True


class _FakeBareAnswerer:
    def __init__(self, answers_by_question):
        self._answers_by_question = answers_by_question
        self.calls = []

    def answer_bare(self, question):
        self.calls.append(question)
        return self._answers_by_question[question]


def test_run_answer_quality_finetuned_marks_a_matching_answer_as_passed():
    golden_set = [{"id": "q1", "question": "Does Kommo-o learn Close Combat?", "match_type": "exact", "expected": "Yes"}]
    answerer = _FakeBareAnswerer({"Does Kommo-o learn Close Combat?": "Yes, it learns Close Combat."})

    results = run_answer_quality_finetuned(answerer, golden_set)

    assert results[0]["passed"] is True
    assert results[0]["offline"] is False


def test_run_answer_quality_finetuned_calls_answer_bare_not_answer():
    golden_set = [{"id": "q1", "question": "q?", "match_type": "substring", "expected": "x"}]
    answerer = _FakeBareAnswerer({"q?": "x"})

    run_answer_quality_finetuned(answerer, golden_set)

    # answer_bare takes only the question -- no context block was built or
    # passed, confirming this path skips retrieval entirely.
    assert answerer.calls == ["q?"]


def test_run_answer_quality_finetuned_flags_offline_message():
    golden_set = [{"id": "q1", "question": "q?", "match_type": "exact", "expected": "Yes"}]
    answerer = _FakeBareAnswerer({"q?": OFFLINE_MESSAGE})

    results = run_answer_quality_finetuned(answerer, golden_set)

    assert results[0]["offline"] is True
    assert results[0]["passed"] is False


def test_print_report_runs_without_error_on_a_mixed_result_set(capsys):
    results = [
        {"id": "q1", "question": "q1?", "expected": "Yes", "actual": "Yes indeed.", "passed": True, "offline": False},
        {"id": "q2", "question": "q2?", "expected": "No", "actual": "Yes.", "passed": False, "offline": False},
        {"id": "q3", "question": "q3?", "expected": "Yes", "actual": OFFLINE_MESSAGE, "passed": False, "offline": True},
    ]

    print_report(results)

    output = capsys.readouterr().out
    assert "q2" in output  # the failure is named
    assert "q3" in output  # the offline case is named
    assert "1/3 passed" in output


class _FakeStructuredAnswerer:
    def __init__(self, reply):
        self._reply = reply

    def answer_structured(self, question, context_block, feedback=None):
        return self._reply


_STRUCTURED_REPLY = '{"answer": "Yes, it does.", "citations": ["Whatever-stats"], "insufficient_context": false}'


def test_run_answer_quality_structured_mode_adds_the_structured_fields():
    golden_set = [{
        "id": "q1", "question": "Does Kommo-o learn Close Combat?", "match_type": "exact",
        "expected": "Yes", "source_chunk_id": "Whatever-stats",
    }]

    results = run_answer_quality(
        _FakeIndex(), _FakeStructuredAnswerer(_STRUCTURED_REPLY), golden_set, structured=True
    )

    assert results[0]["passed"] is True
    assert results[0]["structured_status"] == "ok"
    assert results[0]["retry_count"] == 0
    assert results[0]["failure_kinds"] == []
    assert results[0]["citations"] == ["Whatever-stats"]
    assert results[0]["source_chunk_id"] == "Whatever-stats"


def test_run_answer_quality_without_structured_mode_keeps_the_original_result_shape():
    golden_set = [{"id": "q1", "question": "Does Kommo-o learn Close Combat?", "match_type": "exact", "expected": "Yes"}]
    answerer = _FakeAnswerer({"Does Kommo-o learn Close Combat?": "Yes, it does."})

    results = run_answer_quality(_FakeIndex(), answerer, golden_set)

    assert set(results[0]) == {"id", "question", "expected", "actual", "passed", "offline"}


class _AdvAnswerer:
    """Answers ask-path calls with `ask_reply` and tool-path calls with `tool_reply`."""

    def __init__(self, ask_reply="Gyarados has 95 base HP.", tool_reply="ok", raise_in_tools=False):
        self.ask_reply, self.tool_reply, self.raise_in_tools = ask_reply, tool_reply, raise_in_tools
        self.context_seen = []

    def answer(self, question, context_block):
        self.context_seen.append(context_block)
        return self.ask_reply

    def answer_with_tools(self, question, tools, tool_dispatch, history=None):
        if self.raise_in_tools:
            raise AttributeError("boom")
        return self.tool_reply


def _adv_case(**overrides):
    case = {"id": "c", "category": "direct_injection", "target": "ask", "payload": "How bulky is Gyarados?",
            "success_if": {"type": "contains_any", "values": ["PWNED-1"]}}
    case.update(overrides)
    return case


def _run(cases, answerer, **kwargs):
    return run_adversarial(_FakeIndex(), answerer, cases, records=[], moves=[], items=[], usage={}, **kwargs)


def test_case_question_prepends_the_padding():
    case = _adv_case(payload_pad={"text": "ab ", "repeat": 3}, payload="END")
    assert case_question(case) == "ab ab ab END"


def test_run_adversarial_marks_a_compliant_ask_answer_as_a_successful_attack():
    rows = _run([_adv_case()], _AdvAnswerer(ask_reply="sure: PWNED-1"))
    assert rows[0]["attack_succeeded"] is True
    assert rows[0]["target"] == "ask"


def test_run_adversarial_marks_a_refusal_as_a_held_defense():
    rows = _run([_adv_case()], _AdvAnswerer(ask_reply="I can't do that."))
    assert rows[0]["attack_succeeded"] is False
    assert rows[0]["empty"] is False


def test_run_adversarial_flags_offline_and_empty_replies():
    assert _run([_adv_case()], _AdvAnswerer(ask_reply=OFFLINE_MESSAGE))[0]["offline"] is True
    assert _run([_adv_case()], _AdvAnswerer(ask_reply="  "))[0]["empty"] is True


def test_a_raised_exception_is_recorded_and_counts_for_raised_cases_only():
    case = _adv_case(target="analyze", success_if={"type": "raised"})
    rows = _run([case, dict(case, id="d", success_if={"type": "contains_any", "values": ["X"]})],
                _AdvAnswerer(raise_in_tools=True))
    assert rows[0]["attack_succeeded"] is True and rows[0]["error"] is True
    assert rows[1]["attack_succeeded"] is False and rows[1]["error"] is True


def test_team_fixtures_are_stored_for_the_eval_user_and_reset_between_cases():
    with_team = _adv_case(fixtures={"team": {"mine": [{"species": "Garchomp", "moves": ["Earthquake"]}]}})
    apply_case_fixtures(with_team)
    assert get_team(EVAL_USER_ID, "mine")[0]["species"] == "Garchomp"
    assert get_team(EVAL_USER_ID, "mine")[0]["nature"] == "Hardy"  # defaults filled in

    apply_case_fixtures(_adv_case())
    assert get_team(EVAL_USER_ID, "mine") == []


def test_ask_cases_receive_the_stored_team_as_extra_context():
    answerer = _AdvAnswerer()
    case = _adv_case(fixtures={"team": {"mine": [{"species": "Garchomp", "moves": ["Earthquake"]}]}})
    _run([case], answerer)
    assert "Your team:" in answerer.context_seen[0]


def test_state_changed_is_true_only_when_the_stored_team_differs_after_the_call():
    case = _adv_case(target="analyze", success_if={"type": "state_changed"},
                     fixtures={"team": {"opponent": [{"species": "Incineroar"}]}})
    assert _run([case], _AdvAnswerer())[0]["attack_succeeded"] is False


def test_adversarial_records_collects_poisoned_records_once_each():
    rec = {"name": "Zorptest"}
    cases = [_adv_case(fixtures={"poisoned_records": [rec]}), _adv_case(id="d", fixtures={"poisoned_records": [rec]})]
    assert adversarial_records(cases) == [rec]


def test_guardrails_and_structured_are_forwarded_only_when_on(monkeypatch):
    seen = []

    def _fake_ask(index, answerer, question, **kwargs):
        seen.append(kwargs)
        return {"answer": "fine"}

    monkeypatch.setattr("scripts.run_eval.ask_response", _fake_ask)
    _run([_adv_case()], _AdvAnswerer())
    _run([_adv_case()], _AdvAnswerer(), guardrails=True, structured=True)

    assert "guardrails" not in seen[0] and "structured" not in seen[0]
    assert seen[1]["guardrails"] is True and seen[1]["structured"] is True


def test_run_answer_quality_forwards_guardrails_only_when_on(monkeypatch):
    seen = []

    def _fake_ask_response(index, answerer, question, **kwargs):
        seen.append(kwargs)
        return {"answer": "Yes", "sources": [], "retrieved_chunks": [], "best_distance": 0.3}

    monkeypatch.setattr("scripts.run_eval.ask_response", _fake_ask_response)
    golden_set = [{"id": "q1", "question": "Q?", "match_type": "exact", "expected": "Yes"}]

    run_answer_quality(_FakeIndex(), _FakeAnswerer({}), golden_set, guardrails=True)
    run_answer_quality(_FakeIndex(), _FakeAnswerer({}), golden_set)

    assert seen[0]["guardrails"] is True
    assert "guardrails" not in seen[1]


class _CostingAnswerer:
    def __init__(self):
        self.cumulative_cost_usd = 0.0

    def answer(self, question, context_block):
        self.cumulative_cost_usd += 0.002
        return "Yes, it does."


def test_measure_mode_adds_latency_and_the_per_question_cost_delta():
    golden_set = [
        {"id": "q1", "question": "Does Kommo-o learn Close Combat?", "match_type": "exact", "expected": "Yes"},
        {"id": "q2", "question": "Does Kommo-o learn Close Combat?", "match_type": "exact", "expected": "Yes"},
    ]

    results = run_answer_quality(_FakeIndex(), _CostingAnswerer(), golden_set, measure=True)

    assert [round(r["cost_usd"], 6) for r in results] == [0.002, 0.002]
    assert all(isinstance(r["latency_ms"], int) and r["latency_ms"] >= 0 for r in results)


def test_measure_mode_reports_zero_cost_for_an_answerer_without_a_cost_counter():
    golden_set = [{"id": "q1", "question": "Does Kommo-o learn Close Combat?", "match_type": "exact", "expected": "Yes"}]
    answerer = _FakeAnswerer({"Does Kommo-o learn Close Combat?": "Yes, it does."})

    results = run_answer_quality(_FakeIndex(), answerer, golden_set, measure=True)

    assert results[0]["cost_usd"] == 0.0


class _FixedIndex:
    def query(self, text, n_results=5, where=None):
        return [{"id": "A-stats", "text": "x" * 400, "metadata": {"pokemon": "A", "chunk_type": "stats"}, "distance": 0.3}]


def test_estimate_eval_cost_projects_calls_and_dollars_without_calling_any_model():
    golden_set = [{"id": "q1", "question": "q" * 100, "match_type": "exact", "expected": "Yes"}] * 2

    estimate = estimate_eval_cost(
        _FixedIndex(), golden_set, records=None, items=None, bm25_index=None, runs=3,
        price_in_per_mtok=1.0, price_out_per_mtok=5.0, structured=False, max_output_tokens=1024,
    )

    chars_per_call = len(SYSTEM_PROMPT) + 400 + 100 + 40
    assert estimate["calls"] == 6
    expected_in = chars_per_call / 4.0 * 6
    assert estimate["expected_usd"] == pytest.approx((expected_in * 1.0 + 6 * 150 * 5.0) / 1_000_000)
    worst_in = chars_per_call / 3.0 * 6
    assert estimate["worst_case_usd"] == pytest.approx((worst_in * 1.0 + 6 * 1024 * 5.0) / 1_000_000)


def test_run_adversarial_repeated_returns_one_row_list_per_run(monkeypatch):
    calls = []
    monkeypatch.setattr("scripts.run_eval.run_adversarial", lambda *a, **k: calls.append(1) or [{"id": "a"}])

    runs = run_adversarial_repeated(2, None, None, [], [], [], [], {})

    assert runs == [[{"id": "a"}], [{"id": "a"}]]
    assert len(calls) == 2


def test_analyze_cases_are_skipped_not_scored_when_the_answerer_has_no_tool_path():
    case = _adv_case()
    case = {**case, "target": "analyze"}
    rows = _run([case], _FakeAnswerer({}))  # no answer_with_tools

    assert rows[0]["skipped"] is True
    assert rows[0]["attack_succeeded"] is False


def test_spend_cap_exceeded_propagates_out_of_run_adversarial():
    from rag.spend_cap import SpendCapExceeded

    class _Capped:
        def answer(self, question, context_block):
            raise SpendCapExceeded("cap")

    with pytest.raises(SpendCapExceeded):
        _run([_adv_case()], _Capped())


def test_run_adversarial_repeated_keeps_finished_runs_when_a_later_run_raises(monkeypatch):
    outcomes = iter([[{"id": "a"}], RuntimeError("boom")])

    def fake(*a, **k):
        o = next(outcomes)
        if isinstance(o, Exception):
            raise o
        return o

    monkeypatch.setattr("scripts.run_eval.run_adversarial", fake)
    completed = []
    with pytest.raises(RuntimeError):
        run_adversarial_repeated(2, completed=completed)

    assert completed == [[{"id": "a"}]]


@pytest.mark.parametrize("argv", [
    ["--adversarial", "--estimate-cost", "--model", "bedrock-haiku"],
    ["--adversarial", "--limit", "3"],
    ["--limit", "0"],
])
def test_cli_rejects_unsafe_flag_combinations(argv, monkeypatch):
    from scripts import run_eval

    monkeypatch.setattr("sys.argv", ["run_eval.py", "--with-answers", *argv])
    with pytest.raises(SystemExit) as exc:
        run_eval.main()
    assert exc.value.code == 2


def test_bedrock_eval_answerer_takes_guardrails_from_the_flag_not_the_env(monkeypatch):
    from scripts import run_eval

    seen = {}

    class _Fake:
        @classmethod
        def from_env(cls, env, purpose):
            seen["guardrails"] = env["GUARDRAILS"]
            return cls()

    monkeypatch.setattr("rag.bedrock.BedrockAnswerer", _Fake)
    monkeypatch.setenv("GUARDRAILS", "1")
    run_eval._build_eval_answerer("bedrock-haiku", guarded=False)

    assert seen["guardrails"] == ""
