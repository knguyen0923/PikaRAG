from typing import Optional, Protocol, runtime_checkable


@runtime_checkable
class Answerer(Protocol):
    """What ask_response() / answer_validated() need from an LLM backend.
    Structural: OllamaAnswerer, CircuitBreaker and BedrockAnswerer all
    satisfy it without inheriting from it."""

    def answer(self, question: str, context_block: str) -> str: ...

    def answer_structured(self, question: str, context_block: str, feedback: Optional[str] = None) -> str: ...


@runtime_checkable
class HealthCheckable(Protocol):
    """Backends /llmstatus can probe directly (OllamaAnswerer; not the breaker)."""

    @property
    def model(self) -> str: ...

    def check_health(self) -> dict: ...
