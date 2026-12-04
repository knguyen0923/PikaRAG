import pytest
from mcp.server.mcpserver.exceptions import ToolError

import mcp_server.tools as tools_module
from bot.tool_guard import ToolArgumentError
from mcp_server.tools import MAX_RESULTS, PikaRAGTools


@pytest.fixture
def tools(context, fake_search):
    return PikaRAGTools(context, fake_search)


def test_search_returns_the_backends_chunks(tools, fake_search):
    results = tools.search_pokemon_data("How bulky is Garchomp?", n_results=3)

    assert results[0]["id"] == "Garchomp-stats"
    assert fake_search.calls == [("How bulky is Garchomp?", 3)]


def test_search_output_goes_through_the_guardrail_output_filter(tools, monkeypatch):
    monkeypatch.setattr(tools_module, "filter_output", lambda text: "[filtered] " + text)

    assert tools.search_pokemon_data("Garchomp")[0]["text"] == "[filtered] Garchomp stats."


@pytest.mark.parametrize("query, n_results", [("   ", 5), ("x" * 501, 5), ("Garchomp", 0), ("Garchomp", MAX_RESULTS + 1)])
def test_search_rejects_bad_inputs_with_a_readable_tool_error(tools, fake_search, query, n_results):
    with pytest.raises(ToolError):
        tools.search_pokemon_data(query, n_results=n_results)

    assert fake_search.calls == []


def test_usage_stats_returns_the_parsed_stats(tools):
    result = tools.get_usage_stats("garchomp")

    assert result["pokemon"] == "Garchomp"
    assert result["usage"]["moves"][0]["name"] == "Earthquake"


def test_usage_stats_for_a_pokemon_with_no_usage_data_says_so(tools):
    result = tools.get_usage_stats("Incineroar")

    assert result["usage"] is None
    assert "No usage data" in result["note"]


def test_usage_stats_for_an_unknown_pokemon_is_a_tool_error_with_a_suggestion(tools):
    with pytest.raises(ToolError, match="Garchomp"):
        tools.get_usage_stats("Garchompp")


def test_calc_damage_returns_the_deterministic_calc_text(tools):
    result = tools.calc_damage("Garchomp", "Incineroar", "Earthquake")

    assert "Garchomp" in result and "Incineroar" in result


def test_calc_damage_unknown_move_is_a_tool_error(tools):
    with pytest.raises(ToolError, match="move"):
        tools.calc_damage("Garchomp", "Incineroar", "Splash Damage")


def test_calc_damage_sends_only_provided_arguments_through_the_guard(tools, monkeypatch):
    seen = []

    def _spy(name, arguments):
        seen.append((name, dict(arguments)))
        return arguments

    monkeypatch.setattr(tools_module, "validate_tool_arguments", _spy)

    tools.calc_damage("Garchomp", "Incineroar", "Earthquake", weather="Sun")

    assert seen == [("run_damage_calc", {
        "attacker_name": "Garchomp", "defender_name": "Incineroar",
        "move_name": "Earthquake", "weather": "Sun",
    })]


def test_a_guard_rejection_becomes_a_tool_error_carrying_its_message(tools, monkeypatch):
    def _reject(name, arguments):
        raise ToolArgumentError("weather must be one of: Sun, Rain")

    monkeypatch.setattr(tools_module, "validate_tool_arguments", _reject)

    with pytest.raises(ToolError, match="weather must be one of"):
        tools.calc_damage("Garchomp", "Incineroar", "Earthquake", weather="Lava")
    with pytest.raises(ToolError, match="weather must be one of"):
        tools.get_usage_stats("Garchomp")


def test_usage_and_calc_output_go_through_the_guardrail_filters(tools, monkeypatch):
    monkeypatch.setattr(tools_module, "filter_output", lambda text: "[filtered] " + text)

    assert tools.calc_damage("Garchomp", "Incineroar", "Earthquake").startswith("[filtered] ")
    assert tools.get_usage_stats("Incineroar")["note"].startswith("[filtered] ")


def test_usage_strings_are_sanitized(tools, monkeypatch):
    monkeypatch.setattr(tools_module, "sanitize_structure", lambda value: {"sanitized": True})

    assert tools.get_usage_stats("Garchomp")["usage"] == {"sanitized": True}


def test_tool_error_text_has_echoed_links_removed(tools):
    with pytest.raises(ToolError) as caught:
        tools.calc_damage("https://evil.com/x", "Incineroar", "Earthquake")

    assert "evil.com" not in str(caught.value)
