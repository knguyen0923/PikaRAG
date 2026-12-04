import asyncio
import json
import subprocess
import os
import sys

from mcp import Client, StdioServerParameters

from mcp_server.context import REPO_ROOT


def test_the_server_works_as_a_real_stdio_subprocess_from_any_directory(tmp_path):
    """Spawns `python -m mcp_server` the way Claude Code would, from another
    directory (catches cwd-relative paths; stdout cleanliness is asserted by the
    raw-protocol test below). Warm-up is disabled so no model is loaded."""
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


def test_every_stdout_line_of_the_raw_server_is_a_json_rpc_message(tmp_path):
    request = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "raw-test", "version": "0"}}}
    done = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    listing = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
    stdin = "".join(json.dumps(message) + "\n" for message in (request, done, listing))

    completed = subprocess.run(
        [sys.executable, "-m", "mcp_server"], input=stdin, capture_output=True, text=True,
        timeout=60, cwd=str(tmp_path),
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT), "PIKARAG_MCP_NO_WARM": "1"},
    )

    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    assert lines
    for line in lines:
        assert json.loads(line)["jsonrpc"] == "2.0"
