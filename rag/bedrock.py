"""Claude on Amazon Bedrock via the Converse API (boto3 `bedrock-runtime`).

Mirrors OllamaAnswerer's answer/answer_structured/answer_bare surface so the
rest of the app (ask_response, answer_validated, CircuitBreaker) works
unchanged. Every failure becomes OFFLINE_MESSAGE, same as OllamaAnswerer,
EXCEPT SpendCapExceeded, which propagates so callers can tell "capped" from
"broken". `cumulative_cost_usd` is a plain counter updated without a lock, so under
concurrent calls it can undercount; the spend ledger (rag/spend_cap.py) is atomic and is
the authoritative cap.
"""
import json
import math
from typing import Optional

from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    NoCredentialsError,
    ParamValidationError,
)

from rag.answer import (
    BARE_SYSTEM_PROMPT,
    OFFLINE_MESSAGE,
    STRUCTURED_NUM_PREDICT,
    STRUCTURED_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
)
from rag.guardrails import GUARD_RULE
from rag.schema import AskAnswer
from rag.spend_cap import estimate_cost_usd, month_spend, release, reserve, settle

SUBMIT_TOOL_NAME = "submit_answer"
ANSWER_MAX_TOKENS = 1024
# Deliberately pessimistic: the reservation must never under-estimate, or the
# cap could be overshot. Worst case is 1 token per UTF-8 byte, plus a margin.
TOKEN_MARGIN = 1.1
TOKEN_OVERHEAD = 64
# botocore must NOT retry on its own: every attempt that reaches the model can
# be billed, and a hidden retry would be unledgered. Retries happen above this
# layer (answer_validated / CircuitBreaker), each through its own reservation.
CLIENT_MAX_ATTEMPTS = 1
# Multiplier on the reserved worst case; 1 because CLIENT_MAX_ATTEMPTS is 1.
WORST_CASE_ATTEMPTS = 1
# ClientError codes meaning the request was rejected before any model work.
_REJECTED_CODES = frozenset({
    "ThrottlingException", "TooManyRequestsException", "ValidationException", "AccessDeniedException",
    "ResourceNotFoundException", "ServiceQuotaExceededException", "UnrecognizedClientException",
    "ExpiredTokenException",
})
# BotoCoreErrors raised before the request is sent / processed.
_REJECTED_BOTOCORE = (ConnectTimeoutError, EndpointConnectionError, NoCredentialsError, ParamValidationError)

_SUBMIT_TOOL_CONFIG = {
    "tools": [{
        "toolSpec": {
            "name": SUBMIT_TOOL_NAME,
            "description": "Submit the final answer with the IDs of the context passages it relies on.",
            "inputSchema": {"json": AskAnswer.model_json_schema()},
        }
    }],
    "toolChoice": {"tool": {"name": SUBMIT_TOOL_NAME}},
}
_JSON_ONLY_SUFFIX = " Reply with only the JSON object, no other text."

_REQUIRED_ENV = (
    "BEDROCK_MODEL_ID",
    "BEDROCK_REGION",
    "BEDROCK_PRICE_IN_PER_MTOK",
    "BEDROCK_PRICE_OUT_PER_MTOK",
    "BEDROCK_MONTHLY_CAP_USD",
)


class _CallFailed(Exception):
    pass


def _approx_tokens(text: str) -> int:
    return math.ceil(len(text.encode("utf-8")) * TOKEN_MARGIN) + TOKEN_OVERHEAD


def _rejected_before_processing(error: Exception) -> bool:
    """True only when the failure proves the model never ran (safe to release
    the reservation). Read timeouts, 5xx and parse failures may have been billed."""
    if isinstance(error, ClientError):
        return error.response.get("Error", {}).get("Code", "") in _REJECTED_CODES
    return isinstance(error, _REJECTED_BOTOCORE)


def _extract_text(response: dict) -> str:
    try:
        blocks = response["output"]["message"]["content"]
        return "".join(block["text"] for block in blocks if "text" in block)
    except (KeyError, TypeError) as e:
        print(f"BedrockAnswerer: unexpected response shape: {e!r}")
        raise _CallFailed() from e


def _extract_tool_input_json(response: dict) -> str:
    try:
        for block in response["output"]["message"]["content"]:
            if "toolUse" in block:
                return json.dumps(block["toolUse"]["input"])
    except (KeyError, TypeError) as e:
        print(f"BedrockAnswerer: unexpected response shape: {e!r}")
        raise _CallFailed() from e
    return _extract_text(response)


class BedrockAnswerer:
    def __init__(
        self,
        model_id: str,
        region: str,
        price_in_per_mtok: float,
        price_out_per_mtok: float,
        monthly_cap_usd: float,
        client=None,
        purpose: str = "fallback",
        structured_mode: str = "tool",
        db_path: Optional[str] = None,
        timeout: float = 30.0,
        guarded: bool = False,
    ):
        if structured_mode not in ("tool", "prompt"):
            raise ValueError(f"structured_mode must be 'tool' or 'prompt', got {structured_mode!r}")
        if client is None:
            import boto3
            from botocore.config import Config

            client = boto3.client(
                "bedrock-runtime",
                region_name=region,
                config=Config(connect_timeout=5, read_timeout=timeout, retries={"total_max_attempts": CLIENT_MAX_ATTEMPTS, "mode": "standard"}),
            )
        self._client = client
        self._model_id = model_id
        self._price_in = price_in_per_mtok
        self._price_out = price_out_per_mtok
        self._cap = monthly_cap_usd
        self._purpose = purpose
        self._structured_mode = structured_mode
        self._db_path = db_path
        self._guarded = guarded
        self.cumulative_cost_usd = 0.0

    @classmethod
    def from_env(cls, env, purpose: str, client=None) -> "BedrockAnswerer":
        missing = [name for name in _REQUIRED_ENV if not env.get(name)]
        if missing:
            raise ValueError("Missing Bedrock settings: " + ", ".join(missing))
        try:
            price_in = float(env["BEDROCK_PRICE_IN_PER_MTOK"])
            price_out = float(env["BEDROCK_PRICE_OUT_PER_MTOK"])
            cap = float(env["BEDROCK_MONTHLY_CAP_USD"])
        except ValueError as e:
            raise ValueError("BEDROCK_PRICE_*_PER_MTOK and BEDROCK_MONTHLY_CAP_USD must be numbers") from e
        if not all(math.isfinite(v) for v in (price_in, price_out, cap)):
            raise ValueError("Bedrock prices and BEDROCK_MONTHLY_CAP_USD must be finite numbers (no nan/inf)")
        if price_in < 0 or price_out < 0 or cap <= 0:
            raise ValueError("Bedrock prices must be >= 0 and BEDROCK_MONTHLY_CAP_USD must be > 0")
        return cls(
            model_id=env["BEDROCK_MODEL_ID"],
            region=env["BEDROCK_REGION"],
            price_in_per_mtok=price_in,
            price_out_per_mtok=price_out,
            monthly_cap_usd=cap,
            client=client,
            purpose=purpose,
            structured_mode=env.get("BEDROCK_STRUCTURED_MODE") or "tool",
            guarded=env.get("GUARDRAILS") == "1",
        )

    def _system(self, base: str) -> str:
        # Same guard rule OllamaAnswerer appends when GUARDRAILS=1 (not used for bare).
        return f"{base} {GUARD_RULE}" if self._guarded else base

    @property
    def model(self) -> str:
        return self._model_id

    def _converse(self, system_text: str, user_text: str, max_tokens: int, tool_config: Optional[dict] = None) -> dict:
        prompt_text = system_text + user_text + (json.dumps(tool_config) if tool_config is not None else "")
        worst_case = WORST_CASE_ATTEMPTS * estimate_cost_usd(
            _approx_tokens(prompt_text), max_tokens, self._price_in, self._price_out
        )
        reservation = reserve(worst_case, self._cap, self._purpose, self._model_id, db_path=self._db_path)
        request = {
            "modelId": self._model_id,
            "system": [{"text": system_text}],
            "messages": [{"role": "user", "content": [{"text": user_text}]}],
            "inferenceConfig": {"maxTokens": max_tokens},
        }
        if tool_config is not None:
            request["toolConfig"] = tool_config
        try:
            response = self._client.converse(**request)
        except (BotoCoreError, ClientError) as e:
            print(f"BedrockAnswerer call failed: {type(e).__name__}")
            if _rejected_before_processing(e):
                self._safe_release(reservation)
            else:
                self._keep_worst_case(reservation, worst_case)
            raise _CallFailed() from e
        try:
            input_tokens = int(response["usage"]["inputTokens"])
            output_tokens = int(response["usage"]["outputTokens"])
        except (KeyError, TypeError, ValueError) as e:
            # A 200 response was received: it may be billed, so keep the worst case.
            print(f"BedrockAnswerer: response had no usable usage: {type(e).__name__}")
            self._keep_worst_case(reservation, worst_case)
            raise _CallFailed() from e
        cost = estimate_cost_usd(input_tokens, output_tokens, self._price_in, self._price_out)
        try:
            settle(reservation, input_tokens, output_tokens, cost, db_path=self._db_path)
        except Exception as e:  # noqa: BLE001 -- the call succeeded; the reserved worst case still counts
            print(f"BedrockAnswerer: could not settle reservation: {type(e).__name__}")
        self.cumulative_cost_usd += cost
        return response

    def _safe_release(self, reservation: int) -> None:
        try:
            release(reservation, db_path=self._db_path)
        except Exception as e:  # noqa: BLE001 -- never mask the original failure
            print(f"BedrockAnswerer: could not release reservation: {type(e).__name__}")

    def _keep_worst_case(self, reservation: int, worst_case: float) -> None:
        """The call may have been billed: settle at the reserved worst case."""
        try:
            settle(reservation, 0, 0, worst_case, db_path=self._db_path)
        except Exception as e:  # noqa: BLE001 -- the reservation row still counts either way
            print(f"BedrockAnswerer: could not settle reservation: {type(e).__name__}")
        self.cumulative_cost_usd += worst_case

    def answer(self, question: str, context_block: str) -> str:
        user_text = f"Context:\n{context_block}\n\nQuestion: {question}"
        try:
            return _extract_text(self._converse(self._system(SYSTEM_PROMPT), user_text, ANSWER_MAX_TOKENS))
        except _CallFailed:
            return OFFLINE_MESSAGE

    def answer_structured(self, question: str, context_block: str, feedback: Optional[str] = None) -> str:
        user_text = f"Context:\n{context_block}\n\nQuestion: {question}"
        if feedback:
            user_text += f"\n\nYour previous reply was rejected: {feedback} Reply again with corrected JSON."
        try:
            if self._structured_mode == "tool":
                response = self._converse(
                    self._system(STRUCTURED_SYSTEM_PROMPT), user_text, STRUCTURED_NUM_PREDICT, tool_config=_SUBMIT_TOOL_CONFIG
                )
                return _extract_tool_input_json(response)
            response = self._converse(self._system(STRUCTURED_SYSTEM_PROMPT) + _JSON_ONLY_SUFFIX, user_text, STRUCTURED_NUM_PREDICT)
            return _extract_text(response)
        except _CallFailed:
            return OFFLINE_MESSAGE

    def answer_bare(self, question: str) -> str:
        try:
            return _extract_text(self._converse(BARE_SYSTEM_PROMPT, question, ANSWER_MAX_TOKENS))
        except _CallFailed:
            return OFFLINE_MESSAGE

    def status_note(self) -> str:
        spent = month_spend(db_path=self._db_path)
        return f"Bedrock fallback: {self._model_id} -- ${spent:.2f} of ${self._cap:.2f} used this month"
