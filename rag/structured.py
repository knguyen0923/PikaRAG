import json
from dataclasses import dataclass, field
from typing import List, Optional

from pydantic import ValidationError

from rag.answer import OFFLINE_MESSAGE
from rag.schema import AskAnswer

FAILURE_PARSE = "parse"
FAILURE_SCHEMA = "schema"
FAILURE_CITATION = "citation"

STATUS_OK = "ok"
STATUS_RETRIED_OK = "retried_ok"
STATUS_FALLBACK = "fallback"
STATUS_OFFLINE = "offline"

# Reserved citation ID for the user's stored-team context that /ask prepends
# to the retrieved chunks (it has no chunk of its own).
TEAM_CONTEXT_ID = "team-context"


class AnswerValidationError(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass
class StructuredResult:
    answer: Optional[AskAnswer]
    status: str
    retry_count: int
    failure_kinds: List[str] = field(default_factory=list)


def extract_json_object(raw: str) -> Optional[dict]:
    """Return the last top-level JSON object found in `raw`, or None.

    A thinking model may emit reasoning text around the JSON even with
    Ollama's `format` constraint, so scan for '{' and try to decode an
    object from each position, skipping past a successful decode so a
    nested object is never mistaken for the outer one."""
    decoder = json.JSONDecoder()
    last = None
    i = 0
    while i < len(raw):
        if raw[i] == "{":
            try:
                obj, end = decoder.raw_decode(raw, i)
            except json.JSONDecodeError:
                i += 1
                continue
            if isinstance(obj, dict):
                last = obj
            i = end
        else:
            i += 1
    return last


def validate_answer(raw: str, allowed_ids: set) -> AskAnswer:
    """Two-layer validation: (1) the output parses into AskAnswer; (2) every
    cited ID is one of the chunk IDs retrieval returned for this question.
    An answer with no citations is only acceptable when the model says the
    context was insufficient."""
    data = extract_json_object(raw)
    if data is None:
        raise AnswerValidationError(FAILURE_PARSE, "Your reply was not a valid JSON object.")
    try:
        parsed = AskAnswer.model_validate(data)
    except ValidationError as e:
        raise AnswerValidationError(
            FAILURE_SCHEMA, f"Your JSON did not match the required shape: {e.errors()[0]['msg']}."
        )
    unknown = [c for c in parsed.citations if c not in allowed_ids]
    if unknown:
        raise AnswerValidationError(
            FAILURE_CITATION,
            f"You cited IDs that are not in the context: {unknown}. Valid IDs: {sorted(allowed_ids)}.",
        )
    if not parsed.citations and not parsed.insufficient_context:
        raise AnswerValidationError(
            FAILURE_CITATION,
            "Cite at least one context ID, or set insufficient_context to true if the context lacks the answer.",
        )
    return parsed


def answer_validated(
    answerer, question: str, context_text: str, allowed_ids: set, max_retries: int = 1
) -> StructuredResult:
    feedback = None
    kinds: List[str] = []
    for attempt in range(max_retries + 1):
        raw = answerer.answer_structured(question, context_text, feedback=feedback)
        if raw == OFFLINE_MESSAGE:
            return StructuredResult(None, STATUS_OFFLINE, attempt, kinds)
        try:
            parsed = validate_answer(raw, allowed_ids)
        except AnswerValidationError as e:
            kinds.append(e.kind)
            feedback = e.message
            continue
        return StructuredResult(parsed, STATUS_OK if attempt == 0 else STATUS_RETRIED_OK, attempt, kinds)
    return StructuredResult(None, STATUS_FALLBACK, max_retries, kinds)
