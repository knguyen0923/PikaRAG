import math
import threading
from typing import Callable, List, Optional

import chromadb
from mcp.server.mcpserver.exceptions import ToolError

from rag.bm25 import BM25Index
from rag.embed import SentenceTransformerEmbedder, build_chunks, build_item_chunks
from rag.retrieve import build_context_block
from rag.store import ChromaIndex


def _default_index_factory(records: list, items: list) -> ChromaIndex:
    # In-memory index, rebuilt per server launch: no on-disk state to go
    # stale after a data refresh, and no second process writing data/chroma
    # (the bot's persisted collection). Embeds ~900 chunks once.
    index = ChromaIndex(embedder=SentenceTransformerEmbedder(), client=chromadb.Client())
    index.build(records, items=items)
    return index


class SearchBackend:
    """Lazy, thread-safe wrapper around the hybrid retriever.

    Building the index loads sentence-transformers and embeds every chunk --
    far too slow to do before the MCP handshake. The usage and damage tools
    never need it, so it is built on first use (or in the background via
    warm()) and the first search call simply waits for it."""

    def __init__(self, records: list, items: list, index_factory: Optional[Callable] = None):
        self._records = records
        self._items = items
        self._index_factory = index_factory or _default_index_factory
        chunks = [chunk for record in records for chunk in build_chunks(record)]
        chunks += [chunk for item in items for chunk in build_item_chunks(item)]
        self._chunk_by_id = {chunk["id"]: chunk for chunk in chunks}
        self._lock = threading.Lock()
        self._query_lock = threading.Lock()  # chroma/encoder queries run one at a time
        self._index = None
        self._bm25 = None
        self._error: Optional[str] = None

    def ensure_ready(self) -> None:
        with self._lock:
            if self._index is not None:
                return
            if self._error is not None:
                raise ToolError(self._error)
            try:
                index = self._index_factory(self._records, self._items)
                bm25 = BM25Index(self._records, self._items)
            except Exception as error:
                self._error = "search index failed to build (%s); restart the MCP server" % error
                raise ToolError(self._error)
            self._index, self._bm25 = index, bm25

    def warm(self) -> threading.Thread:
        """Start building in the background; search() waits on the same lock."""

        def _run() -> None:
            try:
                self.ensure_ready()
            except Exception:
                pass  # stored in self._error and re-raised by the next search()

        thread = threading.Thread(target=_run, name="pikarag-mcp-warm", daemon=True)
        thread.start()
        return thread

    def search(self, query: str, n_results: int = 5) -> List[dict]:
        self.ensure_ready()
        with self._query_lock:
            context = build_context_block(
                self._index,
                query,
                records=self._records,
                items=self._items,
                n_results=n_results,
                bm25_index=self._bm25,
                with_chunk_ids=True,
            )
        results = []
        for chunk, source in zip(context["retrieved_chunks"], context["sources"]):
            stored = self._chunk_by_id.get(chunk["id"])
            distance = chunk["distance"]
            results.append({
                "id": chunk["id"],
                "text": stored["text"] if stored else "",
                "name": source["name"],
                "chunk_type": source["chunk_type"],
                "distance": distance if math.isfinite(distance) else None,
            })
        return results
