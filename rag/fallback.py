from typing import Callable, Optional

from rag.answer import OFFLINE_MESSAGE
from rag.circuit_breaker import CircuitBreaker
from rag.spend_cap import SpendCapExceeded


class FallbackAnswerer:
    """Tries `primary` (CircuitBreaker-wrapped Ollama); only if it reports
    OFFLINE_MESSAGE does it try `secondary` (CircuitBreaker-wrapped
    BedrockAnswerer), and only while under the spend cap. Covers /ask only
    -- tool-calling paths use raw_answerer and never reach here."""

    def __init__(self, primary, secondary, status_note: Callable[[], str] = lambda: "", log=print):
        self._primary = primary
        self._secondary = secondary
        self._status_note = status_note
        self._log = log
        self._served = 0
        self._cap_skips = 0

    @property
    def state(self) -> str:
        return self._primary.state

    def answer(self, question: str, context_block: str) -> str:
        return self._route("answer", question, context_block)

    def answer_structured(self, question: str, context_block: str, feedback: Optional[str] = None) -> str:
        return self._route("answer_structured", question, context_block, feedback=feedback)

    def _route(self, method: str, *args, **kwargs) -> str:
        result = getattr(self._primary, method)(*args, **kwargs)
        if result != OFFLINE_MESSAGE:
            return result
        try:
            fallback = getattr(self._secondary, method)(*args, **kwargs)
        except SpendCapExceeded as e:
            self._cap_skips += 1
            self._log(f"Bedrock fallback skipped: {e}")
            return OFFLINE_MESSAGE
        except Exception as e:  # noqa: BLE001 -- a broken fallback must never break /ask
            self._log(f"Bedrock fallback failed ({type(e).__name__}); returning the offline message")
            return OFFLINE_MESSAGE
        if fallback != OFFLINE_MESSAGE:
            self._served += 1
        return fallback

    def fallback_note(self) -> str:
        try:
            note = self._status_note()
        except Exception as e:  # noqa: BLE001 -- /llmstatus must survive a broken ledger
            note = f"Bedrock fallback: status unavailable ({type(e).__name__})"
        return f"{note} | served by fallback: {self._served}, skipped (cap): {self._cap_skips}"


def maybe_wrap_with_bedrock(primary, env, bedrock_factory=None, log=print):
    """Return `primary` unchanged unless BEDROCK_FALLBACK=1 *and* Bedrock is
    fully configured. A misconfiguration is logged and ignored -- an
    optional paid fallback must never stop the bot from starting."""
    if env.get("BEDROCK_FALLBACK") != "1":
        return primary
    try:
        if bedrock_factory is None:
            from rag.bedrock import BedrockAnswerer

            def bedrock_factory(e):
                return BedrockAnswerer.from_env(e, purpose="fallback")

        bedrock = bedrock_factory(env)
    except Exception as e:  # noqa: BLE001 -- any setup failure disables the fallback, never the bot
        log(f"BEDROCK_FALLBACK=1 but the fallback could not be set up, running without it: {e}")
        return primary
    return FallbackAnswerer(primary, CircuitBreaker(bedrock), status_note=bedrock.status_note, log=log)
