import asyncio

from mcp import Client

from mcp_server.server import build_server


def _run(coro):
    return asyncio.run(coro)


def _server(context, fake_search):
    return build_server(context=context, search=fake_search, warm=False)


def test_exactly_the_three_read_only_tools_are_exposed(context, fake_search):
    async def go():
        async with Client(_server(context, fake_search)) as client:
            return (await client.list_tools()).tools

    tools = _run(go())

    assert {tool.name for tool in tools} == {"search_pokemon_data", "get_usage_stats", "calc_damage"}
    assert all(tool.annotations.read_only_hint is True for tool in tools)
    assert not any("team" in tool.name for tool in tools)


def test_each_tool_works_through_a_client_session(context, fake_search):
    async def go():
        async with Client(_server(context, fake_search)) as client:
            search = await client.call_tool("search_pokemon_data", {"query": "Garchomp", "n_results": 2})
            usage = await client.call_tool("get_usage_stats", {"pokemon": "Garchomp"})
            calc = await client.call_tool("calc_damage", {
                "attacker": "Garchomp", "defender": "Incineroar", "move": "Earthquake"})
            return search, usage, calc

    search, usage, calc = _run(go())

    assert not search.is_error and search.structured_content["result"][0]["id"] == "Garchomp-stats"
    assert not usage.is_error and usage.structured_content["result"]["pokemon"] == "Garchomp"
    assert not calc.is_error and "Garchomp" in calc.content[0].text


def test_a_failing_call_is_reported_as_an_error_with_a_readable_message(context, fake_search):
    async def go():
        async with Client(_server(context, fake_search)) as client:
            return await client.call_tool("calc_damage", {
                "attacker": "Garchompp", "defender": "Incineroar", "move": "Earthquake"})

    result = _run(go())

    assert result.is_error
    assert "Garchomp" in result.content[0].text  # the "Did you mean" suggestion survives


def test_n_results_is_bounded_in_the_tool_schema(context, fake_search):
    async def go():
        async with Client(_server(context, fake_search)) as client:
            return (await client.list_tools()).tools

    search = next(tool for tool in _run(go()) if tool.name == "search_pokemon_data")
    schema = search.input_schema["properties"]["n_results"]

    assert schema["minimum"] == 1 and schema["maximum"] == 10
