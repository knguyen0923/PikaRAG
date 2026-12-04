import pytest
from pydantic import ValidationError

from rag.schema import AskAnswer


def test_valid_answer_parses():
    parsed = AskAnswer.model_validate(
        {"answer": "95 base HP.", "citations": ["Gyarados-stats"], "insufficient_context": False}
    )
    assert parsed.citations == ["Gyarados-stats"]


def test_insufficient_context_defaults_to_false_and_citations_to_empty():
    parsed = AskAnswer.model_validate({"answer": "x"})
    assert parsed.insufficient_context is False
    assert parsed.citations == []


def test_missing_answer_is_rejected():
    with pytest.raises(ValidationError):
        AskAnswer.model_validate({"citations": []})


def test_empty_answer_is_rejected():
    with pytest.raises(ValidationError):
        AskAnswer.model_validate({"answer": ""})


def test_wrong_citation_type_is_rejected():
    with pytest.raises(ValidationError):
        AskAnswer.model_validate({"answer": "x", "citations": "Gyarados-stats"})


def test_json_schema_lists_the_three_fields():
    schema = AskAnswer.model_json_schema()
    assert set(schema["properties"]) == {"answer", "citations", "insufficient_context"}
