"""Manual check and example session for the PikaRAG MCP server.

Spawns `python -m mcp_server` over stdio, exactly as Claude Code would, and
calls each tool once. Run from the repo root inside .venv-mcp:

    python scripts/mcp_smoke_client.py            # usage + damage (instant)
    python scripts/mcp_smoke_client.py --search   # also search (first call builds the index)
"""
import argparse
import asyncio
import os
import sys
import time
from pathlib import Path

from mcp import Client, StdioServerParameters

REPO_ROOT = Path(__file__).resolve().parent.parent


async def run(include_search: bool) -> None:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_server"],
        # Skip the background model warm-up unless search is being tested.
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT), "PIKARAG_MCP_NO_WARM": "0" if include_search else "1"},
    )
    async with Client(params, read_timeout_seconds=300) as client:
        print("tools:", sorted(tool.name for tool in (await client.list_tools()).tools))

        result = await client.call_tool("get_usage_stats", {"pokemon": "Garchomp"})
        print("\nget_usage_stats(Garchomp):", result.content[0].text[:300], "...")

        result = await client.call_tool(
            "calc_damage", {"attacker": "Garchomp", "defender": "Incineroar", "move": "Earthquake"}
        )
        print("\ncalc_damage(Garchomp -> Incineroar, Earthquake):\n" + result.content[0].text)

        if include_search:
            start = time.monotonic()
            result = await client.call_tool("search_pokemon_data", {"query": "How bulky is Gyarados?", "n_results": 3})
            print(f"\nsearch_pokemon_data (took {time.monotonic() - start:.1f}s incl. index build):")
            for chunk in result.structured_content["result"]:
                print(f"  [{chunk['id']}] {chunk['text'][:90]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--search", action="store_true", help="also call search_pokemon_data")
    asyncio.run(run(parser.parse_args().search))
