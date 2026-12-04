"""L4: validate tool-call arguments before dispatch.

Shared by bot/agentic.py (the /analyze, chat and mention tool loop) and the
MCP server (mcp_server/tools.py), so both entry points share one guardrail layer.

validate_tool_arguments returns a *cleaned* dict (unknown keys dropped, strings
stripped, enum values canonicalized) or raises ToolArgumentError. Because
ToolArgumentError is a ValueError, raising it unguarded inside
answer_with_tools would be converted to MALFORMED_TOOL_CALL_MESSAGE and a
fallback to plain RAG; bot/agentic.py's guarded dispatch catches it and returns
the message as the tool result instead, so the model can correct itself.
"""
import re

from damage_calc.data.type_chart import ALL_TYPES
from rag.guardrails import CONTROL_CHARS_RE

MAX_NAME_LENGTH = 60

_WEATHER = ("Sun", "Rain", "Sand", "Snow")
_TERRAIN = ("Electric", "Grassy", "Psychic", "Misty")
_LINE_BREAK_RE = re.compile(r"[\r\n\t]")

_TOOL_SPECS = {
    "run_damage_calc": {
        "required": ("attacker_name", "defender_name", "move_name"),
        "optional_text": ("attacker_item", "attacker_ability", "defender_item", "defender_ability"),
        "choices": {
            "attacker_tera": tuple(ALL_TYPES),
            "defender_tera": tuple(ALL_TYPES),
            "weather": _WEATHER,
            "terrain": _TERRAIN,
        },
    },
    "get_stored_team": {"required": (), "optional_text": (), "choices": {}},
    "get_usage_stats": {"required": ("name",), "optional_text": (), "choices": {}},
}
TOOL_NAMES = tuple(_TOOL_SPECS)


class ToolArgumentError(ValueError):
    """The model's tool-call arguments are unusable; the message is safe to show the model."""


def _clean_text(tool: str, field: str, value) -> str:
    if not isinstance(value, str):
        raise ToolArgumentError(f"{tool}: '{field}' must be a string, got {type(value).__name__}.")
    text = value.strip()
    if _LINE_BREAK_RE.search(text) or CONTROL_CHARS_RE.search(text):
        raise ToolArgumentError(f"{tool}: '{field}' must be a single line of plain text.")
    if len(text) > MAX_NAME_LENGTH:
        raise ToolArgumentError(f"{tool}: '{field}' is longer than {MAX_NAME_LENGTH} characters.")
    return text


def _is_blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def validate_tool_arguments(name: str, arguments: dict) -> dict:
    spec = _TOOL_SPECS.get(name)
    if spec is None:
        raise ToolArgumentError(f"Unknown tool '{name}'.")
    if not isinstance(arguments, dict):
        raise ToolArgumentError(f"{name}: arguments must be an object.")

    cleaned = {}
    for field in spec["required"]:
        value = arguments.get(field)
        if _is_blank(value):
            raise ToolArgumentError(f"{name}: '{field}' is required.")
        cleaned[field] = _clean_text(name, field, value)
    for field in spec["optional_text"]:
        value = arguments.get(field)
        if _is_blank(value):
            continue
        cleaned[field] = _clean_text(name, field, value)
    for field, allowed in spec["choices"].items():
        value = arguments.get(field)
        if _is_blank(value):
            continue
        text = _clean_text(name, field, value)
        canonical = next((option for option in allowed if option.casefold() == text.casefold()), None)
        if canonical is None:
            raise ToolArgumentError(f"{name}: '{field}' must be one of {', '.join(allowed)}.")
        cleaned[field] = canonical
    return cleaned
