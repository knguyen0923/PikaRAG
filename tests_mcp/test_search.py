import threading

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_server.search import SearchBackend

_RECORDS = [{
    "name": "Garchomp", "types": ["Dragon", "Ground"],
    "base_stats": {"hp": 108, "attack": 130, "defense": 95, "sp_attack": 80, "sp_defense": 85, "speed": 102},
    "abilities": ["Sand Veil"], "learnset": ["Earthquake"],
}, {
    "name": "Incineroar", "types": ["Fire", "Dark"],
    "base_stats": {"hp": 95, "attack": 115, "defense": 90, "sp_attack": 80, "sp_defense": 90, "speed": 60},
    "abilities": ["Intimidate"], "learnset": ["Flare Blitz"],
}]


class _FakeIndex:
    def __init__(self, matches):
        self._matches = matches

    def query(self, text, n_results=5, where=None):
        return self._matches[:n_results]


def _match(chunk_id="Garchomp-stats", distance=0.4, chunk_type="stats"):
    return {"id": chunk_id, "text": "ignored index text", "distance": distance,
            "metadata": {"pokemon": "Garchomp", "chunk_type": chunk_type}}


class _CountingFactory:
    def __init__(self, matches=None, error=None):
        self.calls = 0
        self._matches = matches if matches is not None else [_match()]
        self._error = error

    def __call__(self, records, items):
        self.calls += 1
        if self._error:
            raise self._error
        return _FakeIndex(self._matches)


def test_search_returns_chunks_with_ids_and_the_stored_chunk_text():
    backend = SearchBackend(_RECORDS, [], index_factory=_CountingFactory())

    results = backend.search("How bulky is Garchomp?")

    assert results[0]["id"] == "Garchomp-stats"
    assert "Dragon/Ground-type" in results[0]["text"]
    assert results[0]["name"] == "Garchomp"
    assert results[0]["chunk_type"] == "stats"
    assert results[0]["distance"] == 0.4


def test_the_index_is_built_once_even_under_concurrent_first_use():
    factory = _CountingFactory()
    backend = SearchBackend(_RECORDS, [], index_factory=factory)

    hits = []
    threads = [threading.Thread(target=lambda: hits.append(backend.search("Garchomp"))) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert factory.calls == 1
    assert len(hits) == 6 and all(hit for hit in hits)


def test_warm_builds_in_the_background_and_search_reuses_it():
    factory = _CountingFactory()
    backend = SearchBackend(_RECORDS, [], index_factory=factory)

    backend.warm().join(timeout=5)
    backend.search("Garchomp")

    assert factory.calls == 1


def test_a_failed_build_is_remembered_and_not_retried_on_every_call():
    factory = _CountingFactory(error=RuntimeError("model download failed"))
    backend = SearchBackend(_RECORDS, [], index_factory=factory)

    for _ in range(3):
        with pytest.raises(ToolError, match="model download failed.*restart"):
            backend.search("Garchomp")

    assert factory.calls == 1


def test_a_keyword_only_hit_with_no_vector_distance_reports_none_not_infinity():
    # Needs >= 2 chunks lacking the term: BM25 IDF is 0 for a term in half the corpus.
    backend = SearchBackend(_RECORDS, [], index_factory=_CountingFactory(matches=[]))

    results = backend.search("Earthquake")

    assert results and all(result["distance"] is None for result in results)
