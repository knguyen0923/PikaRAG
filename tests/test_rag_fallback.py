from rag.answer import OFFLINE_MESSAGE
from rag.circuit_breaker import CircuitBreaker
from rag.fallback import FallbackAnswerer, maybe_wrap_with_bedrock
from rag.spend_cap import SpendCapExceeded


class _Backend:
    def __init__(self, results, raises=None):
        self._results = list(results)
        self._raises = raises
        self.calls = []

    def answer(self, question, context_block):
        self.calls.append(("answer", question))
        if self._raises:
            raise self._raises
        return self._results.pop(0)

    def answer_structured(self, question, context_block, feedback=None):
        self.calls.append(("answer_structured", feedback))
        if self._raises:
            raise self._raises
        return self._results.pop(0)


class _Primary(_Backend):
    state = "closed"


def test_a_healthy_primary_never_touches_bedrock():
    primary, secondary = _Primary(["from ollama"]), _Backend([])

    assert FallbackAnswerer(primary, secondary).answer("q", "ctx") == "from ollama"
    assert secondary.calls == []


def test_an_offline_primary_falls_through_to_bedrock():
    primary, secondary = _Primary([OFFLINE_MESSAGE]), _Backend(["from bedrock"])

    assert FallbackAnswerer(primary, secondary).answer("q", "ctx") == "from bedrock"


def test_structured_calls_forward_the_retry_feedback_to_bedrock():
    primary, secondary = _Primary([OFFLINE_MESSAGE]), _Backend(['{"answer": "x"}'])

    FallbackAnswerer(primary, secondary).answer_structured("q", "ctx", feedback="fix it")

    assert secondary.calls == [("answer_structured", "fix it")]


def test_the_spend_cap_turns_into_the_normal_offline_message_and_is_counted():
    primary, secondary = _Primary([OFFLINE_MESSAGE]), _Backend([], raises=SpendCapExceeded("cap"))
    logged = []
    router = FallbackAnswerer(primary, secondary, log=logged.append)

    assert router.answer("q", "ctx") == OFFLINE_MESSAGE
    assert "skipped" in router.fallback_note()
    assert logged and "cap" in logged[0]


def test_both_backends_down_returns_offline():
    primary, secondary = _Primary([OFFLINE_MESSAGE]), _Backend([OFFLINE_MESSAGE])

    assert FallbackAnswerer(primary, secondary).answer("q", "ctx") == OFFLINE_MESSAGE


def test_state_is_the_primarys_breaker_state_so_llmstatus_keeps_working():
    assert FallbackAnswerer(_Primary([]), _Backend([])).state == "closed"


def test_an_open_primary_breaker_reaches_bedrock_without_waiting():
    breaker = CircuitBreaker(_Primary([OFFLINE_MESSAGE] * 3), failure_threshold=3)
    for _ in range(3):
        breaker.answer("q", "ctx")
    secondary = _Backend(["from bedrock"])

    assert FallbackAnswerer(breaker, secondary).answer("q", "ctx") == "from bedrock"


def test_fallback_note_includes_the_status_text_and_counters():
    primary, secondary = _Primary([OFFLINE_MESSAGE]), _Backend(["ok"])
    router = FallbackAnswerer(primary, secondary, status_note=lambda: "Bedrock fallback: m -- $0.00 of $5.00 used this month")

    router.answer("q", "ctx")

    assert router.fallback_note() == "Bedrock fallback: m -- $0.00 of $5.00 used this month | served by fallback: 1, skipped (cap): 0"


# --- maybe_wrap_with_bedrock ---
def test_the_flag_off_returns_the_primary_unchanged():
    primary = _Primary([])
    assert maybe_wrap_with_bedrock(primary, {}) is primary
    assert maybe_wrap_with_bedrock(primary, {"BEDROCK_FALLBACK": "0"}) is primary


def test_a_misconfigured_fallback_is_logged_and_the_bot_keeps_the_primary():
    primary, logged = _Primary([]), []

    result = maybe_wrap_with_bedrock(primary, {"BEDROCK_FALLBACK": "1"}, log=logged.append)

    assert result is primary
    assert "BEDROCK_MODEL_ID" in logged[0]


def test_a_configured_fallback_wraps_the_primary():
    class _FakeBedrock(_Backend):
        def status_note(self):
            return "note"

    result = maybe_wrap_with_bedrock(
        _Primary([OFFLINE_MESSAGE]), {"BEDROCK_FALLBACK": "1"}, bedrock_factory=lambda env: _FakeBedrock(["ok"])
    )

    assert isinstance(result, FallbackAnswerer)
    assert result.answer("q", "ctx") == "ok"


def test_an_unexpected_secondary_error_becomes_the_offline_message_without_leaking_details():
    import sqlite3

    primary = _Primary([OFFLINE_MESSAGE])
    secondary = _Backend([], raises=sqlite3.OperationalError("secret path /x"))
    logged = []

    assert FallbackAnswerer(primary, secondary, log=logged.append).answer("q", "ctx") == OFFLINE_MESSAGE
    assert "OperationalError" in logged[0] and "secret" not in logged[0]


def test_fallback_note_survives_a_failing_status_note():
    import sqlite3

    def broken():
        raise sqlite3.OperationalError("locked")

    note = FallbackAnswerer(_Primary([]), _Backend([]), status_note=broken).fallback_note()
    assert "unavailable" in note and "served by fallback: 0" in note
