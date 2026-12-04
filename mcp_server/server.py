import os
from typing import Optional

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from mcp_server.context import DataContext, load_context
from mcp_server.search import SearchBackend
from mcp_server.tools import PikaRAGTools

SERVER_INSTRUCTIONS = (
    "Read-only Pokemon VGC doubles data for the current regulation: search "
    "the knowledge base (results carry chunk IDs you can cite), look up "
    "Pikalytics usage stats, and run a deterministic damage calculation. "
    "Always use calc_damage for damage questions; never estimate damage yourself."
)

_READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)


def build_server(
    context: Optional[DataContext] = None,
    search: Optional[SearchBackend] = None,
    warm: bool = True,
) -> MCPServer:
    context = context or load_context()
    search = search or SearchBackend(context.records, context.items)
    tools = PikaRAGTools(context, search)

    server = MCPServer("pikarag", instructions=SERVER_INSTRUCTIONS)
    server.tool(
        name="search_pokemon_data",
        description=(
            "Search PikaRAG's Pokemon stats, movesets and held-item data (hybrid vector + keyword "
            "retrieval). Returns chunks with stable IDs like 'Gyarados-stats' or 'item-Leftovers'."
        ),
        annotations=_READ_ONLY,
    )(tools.search_pokemon_data)
    server.tool(
        name="get_usage_stats",
        description="Competitive usage-rate statistics (moves, items, abilities) for one Pokemon, if available.",
        annotations=_READ_ONLY,
    )(tools.get_usage_stats)
    server.tool(
        name="calc_damage",
        description=(
            "Deterministic VGC damage range for one attacker's move against one defender "
            "(level 50, 31 IVs, neutral stat stages). Use this for any damage question."
        ),
        annotations=_READ_ONLY,
    )(tools.calc_damage)

    if warm:
        search.warm()
    return server


def main() -> None:
    # Stdout carries the MCP protocol on the stdio transport: nothing in this
    # process may print() to it. Warm-up can be disabled for tests.
    server = build_server(warm=os.environ.get("PIKARAG_MCP_NO_WARM") != "1")
    server.run()
