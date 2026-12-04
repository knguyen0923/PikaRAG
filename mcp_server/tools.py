import json
from typing import Any, Dict, List, Optional

from mcp.server.mcpserver.exceptions import ToolError

from bot.agentic import build_tool_dispatch
from bot.commands.ask import MAX_QUESTION_LENGTH
from bot.commands.calc import is_error_response
from bot.pokemon_lookup import find_record, not_found_message
from bot.tool_guard import ToolArgumentError, validate_tool_arguments
from mcp_server.context import DataContext
from mcp_server.search import SearchBackend
from rag.guardrails import filter_output

MAX_RESULTS = 10


class PikaRAGTools:
    """The three read-only tools. Each method is a plain function so it can be
    unit-tested without an MCP session; mcp_server/server.py registers them.

    Damage and usage go through bot.agentic.build_tool_dispatch -- the same
    functions /analyze's model calls -- so there is one implementation, and
    through bot.tool_guard.validate_tool_arguments -- the same guardrail
    layer. get_stored_team is deliberately NOT exposed: it is bound to a
    Discord user id, which an MCP client does not have."""

    def __init__(self, context: DataContext, search: SearchBackend):
        self._context = context
        self._search = search
        self._dispatch = build_tool_dispatch(
            context.records, context.moves, context.items, context.usage, user_id=0
        )

    @staticmethod
    def _guard(name: str, arguments: dict) -> dict:
        try:
            return validate_tool_arguments(name, arguments)
        except ToolArgumentError as error:
            raise ToolError(str(error))

    def search_pokemon_data(self, query: str, n_results: int = 5) -> List[Dict[str, Any]]:
        if not query.strip():
            raise ToolError("query must not be empty.")
        if len(query) > MAX_QUESTION_LENGTH:
            raise ToolError(f"query is too long ({len(query)} characters); keep it under {MAX_QUESTION_LENGTH}.")
        if not 1 <= n_results <= MAX_RESULTS:
            raise ToolError(f"n_results must be between 1 and {MAX_RESULTS}.")
        results = self._search.search(query, n_results=n_results)
        for result in results:
            result["text"] = filter_output(result["text"])
        return results

    def get_usage_stats(self, pokemon: str) -> Dict[str, Any]:
        arguments = self._guard("get_usage_stats", {"name": pokemon})
        record = find_record(self._context.records, arguments["name"])
        if record is None:
            raise ToolError(not_found_message(self._context.records, arguments["name"]))
        raw = self._dispatch["get_usage_stats"](arguments)
        try:
            return {"pokemon": record["name"], "usage": json.loads(raw)}
        except ValueError:
            return {"pokemon": record["name"], "usage": None, "note": raw}

    def calc_damage(
        self,
        attacker: str,
        defender: str,
        move: str,
        attacker_item: Optional[str] = None,
        attacker_ability: Optional[str] = None,
        attacker_tera: Optional[str] = None,
        defender_item: Optional[str] = None,
        defender_ability: Optional[str] = None,
        defender_tera: Optional[str] = None,
        weather: Optional[str] = None,
        terrain: Optional[str] = None,
    ) -> str:
        candidate = {
            "attacker_name": attacker,
            "defender_name": defender,
            "move_name": move,
            "attacker_item": attacker_item,
            "attacker_ability": attacker_ability,
            "attacker_tera": attacker_tera,
            "defender_item": defender_item,
            "defender_ability": defender_ability,
            "defender_tera": defender_tera,
            "weather": weather,
            "terrain": terrain,
        }
        arguments = self._guard("run_damage_calc", {k: v for k, v in candidate.items() if v is not None})
        result = self._dispatch["run_damage_calc"](arguments)
        if is_error_response(result):
            raise ToolError(result)
        return result
