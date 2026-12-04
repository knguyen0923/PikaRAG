import sys

import pytest

from mcp_server.context import DataContext

# The `mcp` SDK needs Python >= 3.10 while the main project and its CI job
# stay on 3.9, so these tests only run in the dedicated "mcp" CI job (and in
# .venv-mcp locally). On 3.9 they are skipped at collection, not failed.
collect_ignore_glob = ["test_*.py"] if sys.version_info < (3, 10) else []

_RECORDS = [
    {
        "name": "Garchomp",
        "types": ["Dragon", "Ground"],
        "base_stats": {"hp": 108, "attack": 130, "defense": 95, "sp_attack": 80, "sp_defense": 85, "speed": 102},
        "abilities": ["Sand Veil", "Rough Skin"],
        "learnset": ["Earthquake", "Dragon Claw"],
    },
    {
        "name": "Incineroar",
        "types": ["Fire", "Dark"],
        "base_stats": {"hp": 95, "attack": 115, "defense": 90, "sp_attack": 80, "sp_defense": 90, "speed": 60},
        "abilities": ["Blaze", "Intimidate"],
        "learnset": ["Flare Blitz", "Knock Off"],
    },
]
_MOVES = [{"name": "Earthquake", "type": "Ground", "category": "Physical", "power": 100, "accuracy": 100, "pp": 10, "effect": None}]
_USAGE = {"Garchomp": {"moves": [{"name": "Earthquake", "usage_pct": 90.0}], "items": [], "abilities": []}}


@pytest.fixture
def context():
    return DataContext(records=_RECORDS, moves=_MOVES, items=[], usage=_USAGE)


class FakeSearch:
    """Stands in for SearchBackend so tool/server tests never load a model."""

    def __init__(self, results=None):
        self.results = results if results is not None else [
            {"id": "Garchomp-stats", "text": "Garchomp stats.", "name": "Garchomp",
             "chunk_type": "stats", "distance": 0.4}
        ]
        self.calls = []

    def search(self, query, n_results=5):
        self.calls.append((query, n_results))
        return [dict(result) for result in self.results]

    def warm(self):
        raise AssertionError("tests must build the server with warm=False")


@pytest.fixture
def fake_search():
    return FakeSearch()
