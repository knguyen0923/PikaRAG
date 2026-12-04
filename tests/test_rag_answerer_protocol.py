from rag.answer import OllamaAnswerer
from rag.answerer_protocol import Answerer, HealthCheckable
from rag.circuit_breaker import CircuitBreaker


class _Minimal:
    def answer(self, question, context_block):
        return "x"

    def answer_structured(self, question, context_block, feedback=None):
        return "{}"


class _MissingStructured:
    def answer(self, question, context_block):
        return "x"


def test_ollama_answerer_satisfies_both_protocols_without_any_change():
    answerer = OllamaAnswerer(host="h:11434")
    assert isinstance(answerer, Answerer)
    assert isinstance(answerer, HealthCheckable)


def test_circuit_breaker_satisfies_answerer_but_not_healthcheckable():
    breaker = CircuitBreaker(_Minimal())
    assert isinstance(breaker, Answerer)
    assert not isinstance(breaker, HealthCheckable)


def test_a_minimal_fake_satisfies_answerer():
    assert isinstance(_Minimal(), Answerer)


def test_an_object_missing_answer_structured_is_not_an_answerer():
    assert not isinstance(_MissingStructured(), Answerer)
