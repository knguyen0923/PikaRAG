import json
import os

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from rag.answer import OFFLINE_MESSAGE
from rag.bedrock import BedrockAnswerer
from rag.spend_cap import SpendCapExceeded, month_spend
from rag.structured import validate_answer


def _text_response(text, in_tok=100, out_tok=20):
    return {
        "output": {"message": {"role": "assistant", "content": [{"text": text}]}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": in_tok, "outputTokens": out_tok, "totalTokens": in_tok + out_tok},
        "metrics": {"latencyMs": 5},
    }


def _tool_response(payload, in_tok=100, out_tok=20):
    return {
        "output": {"message": {"role": "assistant", "content": [
            {"toolUse": {"toolUseId": "t1", "name": "submit_answer", "input": payload}}
        ]}},
        "stopReason": "tool_use",
        "usage": {"inputTokens": in_tok, "outputTokens": out_tok, "totalTokens": in_tok + out_tok},
        "metrics": {"latencyMs": 5},
    }


class _FakeBedrock:
    def __init__(self, responses=None, exception=None):
        self._responses = list(responses or [])
        self._exception = exception
        self.calls = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        if self._exception:
            raise self._exception
        return self._responses.pop(0)


def _answerer(client, tmp_path, cap=10.0, **kwargs):
    return BedrockAnswerer(
        model_id="test-model", region="us-east-1", price_in_per_mtok=1.0, price_out_per_mtok=5.0,
        monthly_cap_usd=cap, client=client, db_path=str(tmp_path / "spend.db"), **kwargs,
    )


def test_answer_sends_a_converse_request_and_returns_the_text(tmp_path):
    client = _FakeBedrock([_text_response("Gyarados has 95 base HP.")])

    result = _answerer(client, tmp_path).answer("How bulky?", "Gyarados base HP: 95.")

    assert result == "Gyarados has 95 base HP."
    sent = client.calls[0]
    assert sent["modelId"] == "test-model"
    assert sent["inferenceConfig"] == {"maxTokens": 1024}
    assert "Gyarados base HP: 95." in sent["messages"][0]["content"][0]["text"]
    assert "toolConfig" not in sent


def test_answer_records_the_actual_token_cost_in_the_ledger(tmp_path):
    client = _FakeBedrock([_text_response("x", in_tok=100, out_tok=20)])
    answerer = _answerer(client, tmp_path)

    answerer.answer("q", "ctx")

    expected = (100 * 1.0 + 20 * 5.0) / 1_000_000
    assert month_spend(db_path=str(tmp_path / "spend.db")) == pytest.approx(expected)
    assert answerer.cumulative_cost_usd == pytest.approx(expected)


def test_structured_tool_mode_forces_the_submit_tool_and_returns_validatable_json(tmp_path):
    payload = {"answer": "95 base HP.", "citations": ["Gyarados-stats"], "insufficient_context": False}
    client = _FakeBedrock([_tool_response(payload)])

    raw = _answerer(client, tmp_path).answer_structured("q", "[Gyarados-stats] Gyarados base HP: 95.")

    sent = client.calls[0]
    assert sent["toolConfig"]["toolChoice"] == {"tool": {"name": "submit_answer"}}
    schema = sent["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]
    assert {"answer", "citations", "insufficient_context"} <= set(schema["properties"])
    assert sent["inferenceConfig"] == {"maxTokens": 2048}
    assert validate_answer(raw, {"Gyarados-stats"}).citations == ["Gyarados-stats"]


def test_structured_tool_mode_falls_back_to_a_text_block_when_there_is_no_tool_use(tmp_path):
    client = _FakeBedrock([_text_response('{"answer": "x", "citations": [], "insufficient_context": true}')])

    raw = _answerer(client, tmp_path).answer_structured("q", "ctx")

    assert json.loads(raw)["insufficient_context"] is True


def test_structured_prompt_mode_sends_no_tool_config(tmp_path):
    client = _FakeBedrock([_text_response('{"answer": "x"}')])

    _answerer(client, tmp_path, structured_mode="prompt").answer_structured("q", "ctx")

    assert "toolConfig" not in client.calls[0]
    assert "only the JSON object" in client.calls[0]["system"][0]["text"]


def test_structured_retry_feedback_is_appended_to_the_user_message(tmp_path):
    client = _FakeBedrock([_text_response("{}")])

    _answerer(client, tmp_path, structured_mode="prompt").answer_structured(
        "q", "ctx", feedback="You cited IDs that are not in the context: ['X']."
    )

    assert "You cited IDs that are not in the context" in client.calls[0]["messages"][0]["content"][0]["text"]


def test_answer_bare_sends_only_the_question(tmp_path):
    client = _FakeBedrock([_text_response("Yes")])

    _answerer(client, tmp_path).answer_bare("Does Gyarados learn Waterfall?")

    text = client.calls[0]["messages"][0]["content"][0]["text"]
    assert text == "Does Gyarados learn Waterfall?"


def test_a_throttling_error_returns_offline_and_releases_the_reservation(tmp_path):
    error = ClientError({"Error": {"Code": "ThrottlingException", "Message": "slow down"}}, "Converse")
    answerer = _answerer(_FakeBedrock(exception=error), tmp_path)

    assert answerer.answer("q", "ctx") == OFFLINE_MESSAGE
    assert month_spend(db_path=str(tmp_path / "spend.db")) == 0.0


def test_a_network_error_returns_offline(tmp_path):
    error = EndpointConnectionError(endpoint_url="https://bedrock-runtime.invalid")
    assert _answerer(_FakeBedrock(exception=error), tmp_path).answer("q", "ctx") == OFFLINE_MESSAGE


def test_a_response_without_usage_keeps_the_worst_case_reservation(tmp_path):
    # A 200 was received, so the call may have been billed: do not release.
    broken = {"output": {"message": {"role": "assistant", "content": [{"text": "hi"}]}}}
    answerer = _answerer(_FakeBedrock([broken]), tmp_path)

    assert answerer.answer("q", "ctx") == OFFLINE_MESSAGE
    assert month_spend(db_path=str(tmp_path / "spend.db")) > 0.0
    assert answerer.cumulative_cost_usd > 0.0


def test_a_read_timeout_keeps_the_reservation(tmp_path):
    from botocore.exceptions import ReadTimeoutError

    error = ReadTimeoutError(endpoint_url="https://bedrock-runtime.invalid")
    answerer = _answerer(_FakeBedrock(exception=error), tmp_path)

    assert answerer.answer("q", "ctx") == OFFLINE_MESSAGE
    assert month_spend(db_path=str(tmp_path / "spend.db")) > 0.0


def test_a_connect_error_releases_the_reservation(tmp_path):
    error = EndpointConnectionError(endpoint_url="https://bedrock-runtime.invalid")
    answerer = _answerer(_FakeBedrock(exception=error), tmp_path)

    answerer.answer("q", "ctx")
    assert month_spend(db_path=str(tmp_path / "spend.db")) == 0.0


def test_a_5xx_client_error_keeps_the_reservation(tmp_path):
    error = ClientError(
        {"Error": {"Code": "InternalServerException", "Message": "x"}, "ResponseMetadata": {"HTTPStatusCode": 500}},
        "Converse",
    )
    answerer = _answerer(_FakeBedrock(exception=error), tmp_path)

    answerer.answer("q", "ctx")
    assert month_spend(db_path=str(tmp_path / "spend.db")) > 0.0


def test_a_failing_release_does_not_mask_the_original_failure(tmp_path, monkeypatch):
    import sqlite3

    import rag.bedrock as bedrock_module

    def boom(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(bedrock_module, "release", boom)
    error = ClientError({"Error": {"Code": "ThrottlingException", "Message": "slow"}}, "Converse")

    assert _answerer(_FakeBedrock(exception=error), tmp_path).answer("q", "ctx") == OFFLINE_MESSAGE


def test_the_estimate_counts_utf8_bytes_tool_config_and_all_retry_attempts():
    from rag.bedrock import WORST_CASE_ATTEMPTS, _SUBMIT_TOOL_CONFIG, _approx_tokens

    assert _approx_tokens("\u30dd" * 100) >= 300  # 3 UTF-8 bytes each, not chars/3
    assert _approx_tokens(json.dumps(_SUBMIT_TOOL_CONFIG)) > 100
    assert WORST_CASE_ATTEMPTS == 1


def test_a_cap_just_below_the_single_attempt_worst_case_blocks_the_call(tmp_path):
    client = _FakeBedrock([_text_response("never sent")])
    # Single attempt, ~1 token per byte: 1 input byte ~ 1 token; cap just below the 1024-out-token worst case @ $5/Mtok.
    answerer = _answerer(client, tmp_path, cap=1024 * 5.0 / 1_000_000 - 1e-9)

    with pytest.raises(SpendCapExceeded):
        answerer.answer("q", "ctx")
    assert client.calls == []


@pytest.mark.parametrize("bad", ["nan", "inf", "-inf"])
@pytest.mark.parametrize("field", ["BEDROCK_MONTHLY_CAP_USD", "BEDROCK_PRICE_IN_PER_MTOK", "BEDROCK_PRICE_OUT_PER_MTOK"])
def test_from_env_rejects_non_finite_numbers(field, bad):
    env = {
        "BEDROCK_MODEL_ID": "m", "BEDROCK_REGION": "us-east-1", "BEDROCK_PRICE_IN_PER_MTOK": "1",
        "BEDROCK_PRICE_OUT_PER_MTOK": "5", "BEDROCK_MONTHLY_CAP_USD": "5",
    }
    env[field] = bad
    with pytest.raises(ValueError):
        BedrockAnswerer.from_env(env, purpose="fallback", client=object())


def test_real_boto3_client_contract_makes_no_network_call(monkeypatch, tmp_path):
    from botocore.httpsession import URLLib3Session

    def no_network(*args, **kwargs):
        raise AssertionError("network access attempted")

    # botocore-specific, so unrelated threads using sockets cannot trip it.
    monkeypatch.setattr(URLLib3Session, "send", no_network)
    test_requests_validate_against_botocores_real_bedrock_model(monkeypatch, tmp_path)


def test_the_cap_blocks_the_call_before_it_is_made(tmp_path):
    client = _FakeBedrock([_text_response("never sent")])
    answerer = _answerer(client, tmp_path, cap=0.0000001)

    with pytest.raises(SpendCapExceeded):
        answerer.answer("q", "ctx")

    assert client.calls == []


def test_status_note_reports_spend_against_the_cap(tmp_path):
    client = _FakeBedrock([_text_response("x", in_tok=1_000_000, out_tok=0)])
    answerer = _answerer(client, tmp_path, cap=10.0)
    answerer.answer("q", "ctx")

    assert answerer.status_note() == "Bedrock fallback: test-model -- $1.00 of $10.00 used this month"


def test_from_env_names_every_missing_setting():
    with pytest.raises(ValueError) as exc:
        BedrockAnswerer.from_env({"BEDROCK_MODEL_ID": "m"}, purpose="eval", client=object())
    assert "BEDROCK_REGION" in str(exc.value)
    assert "BEDROCK_MONTHLY_CAP_USD" in str(exc.value)


def test_from_env_builds_an_answerer_from_a_complete_environment(tmp_path):
    env = {
        "BEDROCK_MODEL_ID": "m", "BEDROCK_REGION": "us-east-1", "BEDROCK_PRICE_IN_PER_MTOK": "1",
        "BEDROCK_PRICE_OUT_PER_MTOK": "5", "BEDROCK_MONTHLY_CAP_USD": "5", "BEDROCK_STRUCTURED_MODE": "prompt",
    }
    answerer = BedrockAnswerer.from_env(env, purpose="eval", client=object())
    assert answerer.model == "m"


def test_requests_validate_against_botocores_real_bedrock_model(monkeypatch, tmp_path):
    """Contract test: botocore's Stubber still runs the real client-side
    parameter validation against the service model, so a malformed request
    shape raises ParamValidationError (which our code would otherwise
    swallow as 'offline'). Stubber short-circuits before any network or
    request signing, so no credentials are involved."""
    import boto3
    from botocore.stub import Stubber

    # Without credentials boto3.client() probes the EC2 metadata service over
    # the network. Pin obviously-fake static creds and disable IMDS/profile
    # lookup so nothing real is read and nothing leaves the process.
    for name in [k for k in os.environ if k.startswith("AWS_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "none"))
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "none"))
    session = boto3.session.Session(
        aws_access_key_id="DUMMY-NOT-A-REAL-KEY", aws_secret_access_key="DUMMY-NOT-A-REAL-SECRET",
        region_name="us-east-1",
    )
    client = session.client("bedrock-runtime")
    stubber = Stubber(client)
    stubber.add_response("converse", _text_response("hi"))
    stubber.add_response("converse", _tool_response({"answer": "x", "citations": [], "insufficient_context": True}))
    stubber.activate()
    answerer = BedrockAnswerer(
        model_id="test-model", region="us-east-1", price_in_per_mtok=1.0, price_out_per_mtok=5.0,
        monthly_cap_usd=10.0, client=client,
    )

    assert answerer.answer("q", "ctx") == "hi"
    assert json.loads(answerer.answer_structured("q", "ctx"))["insufficient_context"] is True
    stubber.assert_no_pending_responses()


def test_guarded_mode_appends_the_guard_rule_to_the_system_prompt(tmp_path):
    from rag.guardrails import GUARD_RULE

    client = _FakeBedrock([_text_response("x"), _text_response("y")])
    guarded = _answerer(client, tmp_path, guarded=True)
    guarded.answer("q", "ctx")
    guarded.answer_bare("q")

    assert GUARD_RULE in client.calls[0]["system"][0]["text"]
    assert GUARD_RULE not in client.calls[1]["system"][0]["text"]


def test_from_env_enables_the_guard_rule_when_guardrails_is_on():
    env = {
        "BEDROCK_MODEL_ID": "m", "BEDROCK_REGION": "us-east-1", "BEDROCK_PRICE_IN_PER_MTOK": "1",
        "BEDROCK_PRICE_OUT_PER_MTOK": "5", "BEDROCK_MONTHLY_CAP_USD": "5", "GUARDRAILS": "1",
    }
    assert BedrockAnswerer.from_env(env, purpose="fallback", client=object())._guarded is True


def test_the_real_client_is_built_with_no_botocore_retries(monkeypatch):
    import boto3

    seen = {}

    def fake_client(service, region_name=None, config=None):
        seen["retries"] = config.retries
        return object()

    monkeypatch.setattr(boto3, "client", fake_client)
    BedrockAnswerer(model_id="m", region="us-east-1", price_in_per_mtok=1, price_out_per_mtok=1, monthly_cap_usd=1)

    assert seen["retries"] == {"total_max_attempts": 1, "mode": "standard"}


@pytest.mark.parametrize("code,status", [("ModelErrorException", 424), ("ModelNotReadyException", 429)])
def test_model_side_4xx_errors_keep_the_worst_case_reserved(tmp_path, code, status):
    error = ClientError({"Error": {"Code": code, "Message": "x"}, "ResponseMetadata": {"HTTPStatusCode": status}}, "Converse")

    assert _answerer(_FakeBedrock(exception=error), tmp_path).answer("q", "ctx") == OFFLINE_MESSAGE
    assert month_spend(db_path=str(tmp_path / "spend.db")) > 0


def test_a_ledger_failure_after_a_successful_call_still_returns_the_answer(tmp_path, monkeypatch):
    from rag import bedrock as bedrock_module

    def boom(*args, **kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(bedrock_module, "settle", boom)

    assert _answerer(_FakeBedrock([_text_response("fine")]), tmp_path).answer("q", "ctx") == "fine"
