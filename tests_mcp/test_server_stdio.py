import asyncio
import os
import sys

from mcp import Client, StdioServerParameters

from mcp_server.context import REPO_ROOT


def test_the_server_works_as_a_real_stdio_subprocess_from_any_directory(tmp_path):
    """Spawns `python -m mcp_server` the way Claude Code would. Catches anything
    that writes to stdout (which would corrupt the protocol) and any cwd-relative
    path. Warm-up is disabled so no embedding model is loaded."""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_server"],
        cwd=str(tmp_path),
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT), "PIKARAG_MCP_NO_WARM": "1"},
    )

    async def go():
        async with Client(params, read_timeout_seconds=60) as client:
            names = {tool.name for tool in (await client.list_tools()).tools}
            usage = await client.call_tool("get_usage_stats", {"pokemon": "Garchomp"})
            calc = await client.call_tool("calc_damage", {
                "attacker": "Garchomp", "defender": "Incineroar", "move": "Earthquake"})
            return names, usage, calc

    names, usage, calc = asyncio.run(go())

    assert names == {"search_pokemon_data", "get_usage_stats", "calc_damage"}
    assert not usage.is_error and not calc.is_error
    assert "Garchomp" in calc.content[0].text
