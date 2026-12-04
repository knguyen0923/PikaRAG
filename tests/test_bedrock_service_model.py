"""Pins our assumptions about the Bedrock Converse API to the botocore
service model that ships inside the installed boto3 -- fully offline, no
AWS account, no credentials, no network. If botocore ever renames one of
these members, this fails in CI before a paid call does."""
import botocore.session


def _converse():
    return botocore.session.get_session().get_service_model("bedrock-runtime").operation_model("Converse")


def test_converse_accepts_the_request_members_the_answerer_sends():
    members = set(_converse().input_shape.members)
    assert {"modelId", "messages", "system", "inferenceConfig", "toolConfig"} <= members


def test_tool_config_supports_a_forced_tool_choice():
    tool_config = _converse().input_shape.members["toolConfig"]
    assert {"tools", "toolChoice"} <= set(tool_config.members)
    assert {"auto", "any", "tool"} <= set(tool_config.members["toolChoice"].members)


def test_converse_reports_token_usage_and_a_stop_reason():
    output = _converse().output_shape.members
    assert {"output", "stopReason", "usage", "metrics"} <= set(output)
    assert {"inputTokens", "outputTokens", "totalTokens"} <= set(output["usage"].members)
