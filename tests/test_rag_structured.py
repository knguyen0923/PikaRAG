import json

import pytest

from rag.answer import OFFLINE_MESSAGE
from rag.structured import (
    FAILURE_CITATION,
    FAILURE_PARSE,
    FAILURE_SCHEMA,
    AnswerValidationError,
    answer_validated,
    extract_json_object,
    validate_answer,
)

ALLOWED = {"Gyarados-stats", "Gyarados-moveset"}


def _reply(answer="95 base HP.", citations=("Gyarados-stats",), insufficient=False):
    return json.dumps({"answer": answer, "citations": list(citations), "insufficient_context": insufficient})


# --- extract_json_object ---
def test_extract_returns_the_object_from_clean_json():
    assert extract_json_object('{"a": 1}') == {"a": 1}


def test_extract_takes_the_last_object_when_reasoning_text_comes_first():
    raw = 'Let me think {not json} ... final: {"answer": "x", "citations": []}'
    assert extract_json_object(raw) == {"answer": "x", "citations": []}


def test_extract_returns_the_outer_object_not_a_nested_one():
    assert extract_json_object('{"a": {"b": 1}}') == {"a": {"b": 1}}


def test_extract_returns_none_when_there_is_no_json():
    assert extract_json_object("I think the answer is 95.") is None


# --- validate_answer: the five roadmap cases ---
def test_valid_output_passes():
    parsed = validate_answer(_reply(), ALLOWED)
    assert parsed.answer == "95 base HP."


def test_malformed_json_is_a_parse_failure():
    with pytest.raises(AnswerValidationError) as exc:
        validate_answer("{not json", ALLOWED)
    assert exc.value.kind == FAILURE_PARSE


def test_schema_invalid_json_is_a_schema_failure():
    with pytest.raises(AnswerValidationError) as exc:
        validate_answer(json.dumps({"citations": ["Gyarados-stats"]}), ALLOWED)
    assert exc.value.kind == FAILURE_SCHEMA


def test_fabricated_chunk_id_is_a_citation_failure_naming_the_bad_id():
    with pytest.raises(AnswerValidationError) as exc:
        validate_answer(_reply(citations=("Gyarados-stats", "Mewtwo-stats")), ALLOWED)
    assert exc.value.kind == FAILURE_CITATION
    assert "Mewtwo-stats" in exc.value.message


def test_empty_citations_with_insufficient_context_true_is_valid():
    parsed = validate_answer(_reply(answer="I don't know.", citations=(), insufficient=True), ALLOWED)
    assert parsed.insufficient_context is True


def test_empty_citations_with_insufficient_context_false_is_a_citation_failure():
    with pytest.raises(AnswerValidationError) as exc:
        validate_answer(_reply(citations=()), ALLOWED)
    assert exc.value.kind == FAILURE_CITATION


def test_json_wrapped_in_reasoning_text_is_still_accepted():
    parsed = validate_answer("Thinking...\n" + _reply(), ALLOWED)
    assert parsed.citations == ["Gyarados-stats"]


# --- answer_validated: retry / fallback / offline ---
class _FakeAnswerer:
    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = []

    def answer_structured(self, question, context_block, feedback=None):
        self.calls.append(feedback)
        return self._replies.pop(0)


def test_valid_first_attempt_has_status_ok_and_no_retry():
    result = answer_validated(_FakeAnswerer([_reply()]), "q", "ctx", ALLOWED)
    assert (result.status, result.retry_count, result.failure_kinds) == ("ok", 0, [])


def test_invalid_then_valid_retries_once_with_the_error_as_feedback():
    answerer = _FakeAnswerer([_reply(citations=("Fake-stats",)), _reply()])
    result = answer_validated(answerer, "q", "ctx", ALLOWED)
    assert result.status == "retried_ok"
    assert result.retry_count == 1
    assert result.failure_kinds == [FAILURE_CITATION]
    assert answerer.calls[0] is None
    assert "Fake-stats" in answerer.calls[1]


def test_two_invalid_replies_fall_back_without_a_third_call():
    answerer = _FakeAnswerer(["garbage", "still garbage"])
    result = answer_validated(answerer, "q", "ctx", ALLOWED)
    assert result.status == "fallback"
    assert result.answer is None
    assert result.failure_kinds == [FAILURE_PARSE, FAILURE_PARSE]
    assert len(answerer.calls) == 2


def test_offline_message_short_circuits_with_no_retry():
    answerer = _FakeAnswerer([OFFLINE_MESSAGE])
    result = answer_validated(answerer, "q", "ctx", ALLOWED)
    assert result.status == "offline"
    assert len(answerer.calls) == 1
