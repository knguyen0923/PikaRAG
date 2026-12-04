"""Stored-team text formatting. Discord-free so the MCP server and the eval
harness can use it without importing discord.py."""
from typing import Optional

from bot.team_store import get_team
from rag.guardrails import sanitize_field


def _identity(value):
    return value


def format_team_block(team: list, label: str, sanitize: bool = False) -> str:
    if not team:
        return ""
    clean = sanitize_field if sanitize else _identity
    lines = [f"{label}:"]
    for member in team:
        item = f" @ {clean(member['item'])}" if member["item"] else ""
        ability = f" ({clean(member['ability'])})" if member["ability"] else ""
        tera = f" -- Tera {clean(member['tera_type'])}" if member["tera_type"] else ""
        moves = ", ".join(clean(m) for m in member["moves"]) if member["moves"] else "no known moves"
        lines.append(f"- {clean(member['species'])}{item}{ability}{tera} -- {clean(member['nature'])} -- {moves}")
    return "\n".join(lines)


def team_context(user_id: int, sanitize: bool = False) -> Optional[str]:
    """The stored-team text /ask prepends as extra_context (both sides, blank
    when nothing is stored). Used by bot/main.py's /ask handler and the eval
    harness, so they cannot drift apart."""
    kwargs = {"sanitize": True} if sanitize else {}
    blocks = [
        format_team_block(get_team(user_id, "mine"), "Your team", **kwargs),
        format_team_block(get_team(user_id, "opponent"), "Opponent's team", **kwargs),
    ]
    return "\n\n".join(block for block in blocks if block) or None
