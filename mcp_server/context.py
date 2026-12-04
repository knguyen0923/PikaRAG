import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

# Anchored to the repo, not the current directory: Claude Code launches an
# MCP server from whatever directory the user happens to be in, while the
# bot's own loaders (bot/main.py) use cwd-relative paths.
REPO_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class DataContext:
    records: list
    moves: list
    items: list
    usage: dict


def load_context(root: Optional[Path] = None) -> DataContext:
    base = Path(root) if root is not None else REPO_ROOT
    usage_path = base / "data/processed/pikalytics_usage.json"
    return DataContext(
        records=json.loads((base / "data/processed/pokemon_records.json").read_text()),
        moves=json.loads((base / "data/source/vgc_moves.json").read_text())["moves"],
        items=json.loads((base / "data/source/vgc_items.json").read_text()),
        usage=json.loads(usage_path.read_text()) if usage_path.exists() else {},
    )
