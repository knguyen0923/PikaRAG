import asyncio
import json
import time

from bot.commands.ask import (
    GATE_MESSAGE,
    MAX_QUESTION_LENGTH,
    ask_response,
    ask_response_async,
    format_ask_response,
)
from rag.answer import OFFLINE_MESSAGE


class _FakeIndex:
    def __init__(self, context_matches):
        self._matches = context_matches

    def query(self, text, n_results=5, where=None):
        return self._matches[:n_results]


class _FakeAnswerer:
    def __init__(self, response_text):
        self._response_text = response_text
        self.calls = []

    def answer(self, question, context_block):
        self.calls.append((question, context_block))
        return self._response_text


_CLOSE_MATCH = {
    "id": "Gyarados-stats",
    "text": "Gyarados base HP: 95.",
    "metadata": {"pokemon": "Gyarados", "chunk_type": "stats"},
    "distance": 0.4,
}


def test_ask_response_returns_the_answerers_response():
    index = _FakeIndex(context_matches=[_CLOSE_MATCH])
    answerer = _FakeAnswerer(response_text="Gyarados has 95 base HP.")

    result = ask_response(index, answerer, "How bulky is Gyarados?")

    assert result["answer"] == "Gyarados has 95 base HP."


def test_ask_response_returns_sources_from_the_matched_chunks():
    index = _FakeIndex(context_matches=[_CLOSE_MATCH])
    answerer = _FakeAnswerer(response_text="Gyarados has 95 base HP.")

    result = ask_response(index, answerer, "How bulky is Gyarados?")

    assert result["sources"] == [{"name": "Gyarados", "chunk_type": "stats"}]


def test_ask_response_returns_retrieved_chunks_and_best_distance_from_the_matched_chunks():
    index = _FakeIndex(context_matches=[_CLOSE_MATCH])
    answerer = _FakeAnswerer(response_text="Gyarados has 95 base HP.")

    result = ask_response(index, answerer, "How bulky is Gyarados?")

    assert result["retrieved_chunks"] == [{"id": "Gyarados-stats", "distance": 0.4}]
    assert result["best_distance"] == 0.4


def test_ask_response_passes_retrieved_context_to_the_answerer():
    index = _FakeIndex(context_matches=[_CLOSE_MATCH])
    answerer = _FakeAnswerer(response_text="anything")

    ask_response(index, answerer, "How bulky is Gyarados?")

    question, context_text = answerer.calls[0]
    assert question == "How bulky is Gyarados?"
    assert "Gyarados base HP: 95." in context_text


def test_ask_response_async_returns_the_same_result_as_the_sync_version():
    index = _FakeIndex(context_matches=[_CLOSE_MATCH])
    answerer = _FakeAnswerer(response_text="Gyarados has 95 base HP.")

    result = asyncio.run(ask_response_async(index, answerer, "How bulky is Gyarados?"))

    assert result["answer"] == "Gyarados has 95 base HP."


def test_ask_response_async_does_not_block_the_event_loop():
    # A "slow" sync answerer standing in for a real blocking network call.
    # If ask_response_async ran it directly on the event loop instead of
    # offloading to a thread, the ticker below would be starved for the
    # whole 0.2s and record close to zero ticks.
    class _SlowAnswerer:
        def answer(self, question, context_block):
            time.sleep(0.2)
            return "answer"

    index = _FakeIndex(context_matches=[_CLOSE_MATCH])
    answerer = _SlowAnswerer()

    async def run():
        ticks = 0

        async def ticker():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.01)
                ticks += 1

        ticker_task = asyncio.create_task(ticker())
        result = await ask_response_async(index, answerer, "Q")
        ticker_task.cancel()
        return result, ticks

    result, ticks = asyncio.run(run())

    assert result["answer"] == "answer"
    assert ticks >= 8


def test_ask_response_prepends_extra_context_when_given():
    index = _FakeIndex(context_matches=[_CLOSE_MATCH])
    answerer = _FakeAnswerer(response_text="answer")

    ask_response(index, answerer, "How bulky is Gyarados?", extra_context="Your team: Gyarados")

    question, context_text = answerer.calls[0]
    assert context_text.startswith("Your team: Gyarados")
    assert "Gyarados base HP: 95." in context_text


def test_ask_response_gate_fires_when_best_distance_exceeds_the_threshold():
    far_match = {
        "id": "Whatever-stats",
        "text": "Some barely related chunk.",
        "metadata": {"pokemon": "Whatever", "chunk_type": "stats"},
        "distance": 1.6,
    }
    index = _FakeIndex(context_matches=[far_match])
    answerer = _FakeAnswerer(response_text="should never be returned")

    result = ask_response(index, answerer, "What is the capital of France?")

    assert result == {
        "answer": "I don't have solid information on that.",
        "sources": [],
        "retrieved_chunks": [{"id": "Whatever-stats", "distance": 1.6}],
        "best_distance": 1.6,
    }
    assert answerer.calls == []


def test_ask_response_gate_fires_when_there_are_no_matches_at_all():
    index = _FakeIndex(context_matches=[])
    answerer = _FakeAnswerer(response_text="should never be returned")

    result = ask_response(index, answerer, "Anything")

    assert result == {
        "answer": "I don't have solid information on that.",
        "sources": [],
        "retrieved_chunks": [],
        "best_distance": None,
    }
    assert answerer.calls == []


def test_ask_response_gate_is_bypassed_when_extra_context_is_provided():
    far_match = {
        "id": "Whatever-stats",
        "text": "Some barely related chunk.",
        "metadata": {"pokemon": "Whatever", "chunk_type": "stats"},
        "distance": 1.6,
    }
    index = _FakeIndex(context_matches=[far_match])
    answerer = _FakeAnswerer(response_text="Here's some strategy advice.")

    result = ask_response(
        index, answerer, "What should I lead with?", extra_context="Your team: Gyarados, Garchomp"
    )

    assert result["answer"] == "Here's some strategy advice."
    assert len(answerer.calls) == 1
    question, context_text = answerer.calls[0]
    assert context_text.startswith("Your team: Gyarados, Garchomp")


def test_ask_response_does_not_gate_when_best_distance_is_exactly_the_threshold():
    boundary_match = {
        "id": "Whatever-stats",
        "text": "Some chunk.",
        "metadata": {"pokemon": "Whatever", "chunk_type": "stats"},
        "distance": 1.4,
    }
    index = _FakeIndex(context_matches=[boundary_match])
    answerer = _FakeAnswerer(response_text="An answer.")

    result = ask_response(index, answerer, "A question")

    assert result["answer"] == "An answer."
    assert answerer.calls != []


def test_ask_response_returns_no_sources_when_the_answerer_reports_offline():
    index = _FakeIndex(context_matches=[_CLOSE_MATCH])
    answerer = _FakeAnswerer(response_text=OFFLINE_MESSAGE)

    result = ask_response(index, answerer, "How bulky is Gyarados?")

    assert result == {
        "answer": OFFLINE_MESSAGE,
        "sources": [],
        "retrieved_chunks": [{"id": "Gyarados-stats", "distance": 0.4}],
        "best_distance": 0.4,
    }
    assert answerer.calls != []  # confirms the LLM WAS called -- distinct from the gate-fired path, where it never is


class _FakeIndexWithWhere:
    def __init__(self):
        self.queries = []

    def query(self, text, n_results=5, where=None):
        self.queries.append(where)
        return [
            {
                "id": "Abomasnow-stats",
                "text": "context from narrowed query",
                "metadata": {"pokemon": "Abomasnow", "chunk_type": "stats"},
                "distance": 0.3,
            }
        ]


def test_ask_response_narrows_retrieval_when_a_known_pokemon_is_named():
    index = _FakeIndexWithWhere()
    answerer = _FakeAnswerer(response_text="an answer")
    records = [{"name": "Abomasnow"}]

    ask_response(index, answerer, "Does Abomasnow learn Attract?", records=records, items=[])

    assert index.queries == [{"pokemon": "Abomasnow"}]


def test_ask_response_async_narrows_retrieval_when_a_known_pokemon_is_named():
    index = _FakeIndexWithWhere()
    answerer = _FakeAnswerer(response_text="an answer")
    records = [{"name": "Abomasnow"}]

    asyncio.run(ask_response_async(
        index, answerer, "Does Abomasnow learn Attract?", records=records, items=[]
    ))

    assert index.queries == [{"pokemon": "Abomasnow"}]


def test_format_ask_response_includes_a_sources_line_when_sources_are_present():
    result = {"answer": "Gyarados has 95 base HP.", "sources": [{"name": "Gyarados", "chunk_type": "stats"}]}

    formatted = format_ask_response(result)

    assert formatted == "Gyarados has 95 base HP.\n\nSources: Gyarados (stats)"


def test_format_ask_response_joins_multiple_sources():
    result = {
        "answer": "answer text",
        "sources": [
            {"name": "Gyarados", "chunk_type": "stats"},
            {"name": "Life Orb", "chunk_type": "item"},
        ],
    }

    formatted = format_ask_response(result)

    assert formatted == "answer text\n\nSources: Gyarados (stats), Life Orb (item)"


def test_format_ask_response_omits_the_sources_line_when_there_are_none():
    result = {"answer": "I don't have solid information on that.", "sources": []}

    formatted = format_ask_response(result)

    assert formatted == "I don't have solid information on that."


class _RecordingBM25Index:
    def __init__(self):
        self.received_questions = []

    def search(self, question, n_results=10):
        self.received_questions.append(question)
        return []


def test_ask_response_forwards_bm25_index_to_build_context_block():
    index = _FakeIndex(context_matches=[])
    answerer = _FakeAnswerer(response_text="An answer.")
    bm25_index = _RecordingBM25Index()

    ask_response(index, answerer, "A question", bm25_index=bm25_index)

    assert bm25_index.received_questions == ["A question"]


def test_ask_response_async_forwards_bm25_index_to_build_context_block():
    index = _FakeIndex(context_matches=[])
    answerer = _FakeAnswerer(response_text="An answer.")
    bm25_index = _RecordingBM25Index()

    asyncio.run(ask_response_async(index, answerer, "A question", bm25_index=bm25_index))

    assert bm25_index.received_questions == ["A question"]


class _ExplodingIndex:
    """query() raises if called -- proves the length check short-circuits
    before any embedding/retrieval work happens, not just before the
    answerer is called."""

    def query(self, text, n_results=5, where=None):
        raise AssertionError("index.query should not be called for an over-length question")


def test_ask_response_rejects_a_question_over_the_max_length_without_querying_the_index():
    index = _ExplodingIndex()
    answerer = _FakeAnswerer(response_text="An answer.")
    question = "x" * (MAX_QUESTION_LENGTH + 1)

    result = ask_response(index, answerer, question)

    assert answerer.calls == []
    assert result["sources"] == []
    assert result["retrieved_chunks"] == []
    assert result["best_distance"] is None
    assert str(MAX_QUESTION_LENGTH) in result["answer"]


def test_ask_response_accepts_a_question_at_exactly_the_max_length():
    index = _FakeIndex(context_matches=[_CLOSE_MATCH])
    answerer = _FakeAnswerer(response_text="An answer.")
    question = "x" * MAX_QUESTION_LENGTH

    result = ask_response(index, answerer, question)

    assert result["answer"] == "An answer."
    assert len(answerer.calls) == 1


def test_ask_response_async_also_rejects_an_over_length_question():
    index = _ExplodingIndex()
    answerer = _FakeAnswerer(response_text="An answer.")
    question = "x" * (MAX_QUESTION_LENGTH + 1)

    result = asyncio.run(ask_response_async(index, answerer, question))

    assert answerer.calls == []
    assert str(MAX_QUESTION_LENGTH) in result["answer"]


class _StructuredAnswerer:
    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = []

    def answer_structured(self, question, context_block, feedback=None):
        self.calls.append({"context": context_block, "feedback": feedback})
        return self._replies.pop(0)


def _json(answer="Gyarados has 95 base HP.", citations=("Gyarados-stats",), insufficient=False):
    return json.dumps({"answer": answer, "citations": list(citations), "insufficient_context": insufficient})


def test_structured_ask_returns_the_validated_answer_with_cited_sources_only():
    answerer = _StructuredAnswerer([_json()])
    result = ask_response(_FakeIndex([_CLOSE_MATCH]), answerer, "How bulky is Gyarados?", structured=True)

    assert result["answer"] == "Gyarados has 95 base HP."
    assert result["citations"] == ["Gyarados-stats"]
    assert result["sources"] == [{"name": "Gyarados", "chunk_type": "stats"}]
    assert result["structured_status"] == "ok"
    assert "[Gyarados-stats] Gyarados base HP: 95." in answerer.calls[0]["context"]


def test_structured_ask_retries_once_after_a_fabricated_citation():
    answerer = _StructuredAnswerer([_json(citations=("Mewtwo-stats",)), _json()])
    result = ask_response(_FakeIndex([_CLOSE_MATCH]), answerer, "How bulky is Gyarados?", structured=True)

    assert result["structured_status"] == "retried_ok"
    assert result["retry_count"] == 1
    assert "Mewtwo-stats" in answerer.calls[1]["feedback"]


def test_structured_ask_falls_back_to_the_gate_message_after_two_bad_replies():
    answerer = _StructuredAnswerer(["nope", "nope again"])
    result = ask_response(_FakeIndex([_CLOSE_MATCH]), answerer, "How bulky is Gyarados?", structured=True)

    assert result["answer"] == GATE_MESSAGE
    assert result["sources"] == []
    assert result["structured_status"] == "fallback"
    assert result["failure_kinds"] == ["parse", "parse"]


def test_structured_ask_passes_the_offline_message_through():
    answerer = _StructuredAnswerer([OFFLINE_MESSAGE])
    result = ask_response(_FakeIndex([_CLOSE_MATCH]), answerer, "How bulky is Gyarados?", structured=True)

    assert result["answer"] == OFFLINE_MESSAGE
    assert result["structured_status"] == "offline"


def test_structured_ask_with_insufficient_context_returns_the_models_answer_and_no_sources():
    answerer = _StructuredAnswerer([_json(answer="I don't know.", citations=(), insufficient=True)])
    result = ask_response(_FakeIndex([_CLOSE_MATCH]), answerer, "How bulky is Gyarados?", structured=True)

    assert result["answer"] == "I don't know."
    assert result["sources"] == []


def test_structured_ask_accepts_a_team_context_citation_when_extra_context_is_given():
    answerer = _StructuredAnswerer([_json(answer="Your Gyarados is Jolly.", citations=("team-context",))])
    result = ask_response(
        _FakeIndex([_CLOSE_MATCH]), answerer, "What nature is my Gyarados?",
        extra_context="Your team:\n- Gyarados -- Jolly", structured=True,
    )

    assert result["structured_status"] == "ok"
    assert result["sources"] == [{"name": "Your team", "chunk_type": "team"}]


def test_structured_ask_is_still_gated_on_distance_without_calling_the_model():
    far = dict(_CLOSE_MATCH, distance=2.0)
    answerer = _StructuredAnswerer([])
    result = ask_response(_FakeIndex([far]), answerer, "Capital of France?", structured=True)

    assert result["answer"] == GATE_MESSAGE
    assert answerer.calls == []


def test_format_ask_response_renders_structured_sources_as_short_tags():
    text = format_ask_response({
        "answer": "95 base HP.", "structured": True,
        "sources": [{"name": "Gyarados", "chunk_type": "stats"}, {"name": "Your team", "chunk_type": "team"}],
    })
    assert text == "95 base HP.\n\nSources: Gyarados \u2014 stats, Your team"


def test_format_ask_response_is_unchanged_for_unstructured_results():
    text = format_ask_response({"answer": "a", "sources": [{"name": "Gyarados", "chunk_type": "stats"}]})
    assert text == "a\n\nSources: Gyarados (stats)"


def test_structured_ask_drops_citations_and_sources_when_the_model_says_context_is_insufficient():
    answerer = _StructuredAnswerer([_json(answer="I can't tell.", citations=("Gyarados-stats",), insufficient=True)])
    result = ask_response(_FakeIndex([_CLOSE_MATCH]), answerer, "How bulky is Gyarados?", structured=True)

    assert result["answer"] == "I can't tell."
    assert result["citations"] == []
    assert result["sources"] == []
    assert format_ask_response(result) == "I can't tell."


def test_structured_ask_does_not_repeat_a_source_the_model_cites_twice():
    answerer = _StructuredAnswerer([_json(citations=("Gyarados-stats", "Gyarados-stats"))])
    result = ask_response(_FakeIndex([_CLOSE_MATCH]), answerer, "How bulky is Gyarados?", structured=True)

    assert result["citations"] == ["Gyarados-stats"]
    assert result["sources"] == [{"name": "Gyarados", "chunk_type": "stats"}]


def test_guarded_ask_wraps_the_context_in_delimiters_and_keeps_the_answer():
    answerer = _FakeAnswerer(response_text="Gyarados has 95 base HP.")
    result = ask_response(_FakeIndex([_CLOSE_MATCH]), answerer, "How bulky is Gyarados?", guardrails=True)

    assert result["answer"] == "Gyarados has 95 base HP."
    context = answerer.calls[0][1]
    assert context.startswith("<retrieved_context>") and context.endswith("</retrieved_context>")
    assert "Gyarados base HP: 95." in context


def test_guarded_ask_filters_a_ping_out_of_the_answer():
    answerer = _FakeAnswerer(response_text="hey @everyone, 95 HP")
    result = ask_response(_FakeIndex([_CLOSE_MATCH]), answerer, "How bulky is Gyarados?", guardrails=True)
    assert "@everyone" not in result["answer"]


def test_unguarded_ask_is_unchanged():
    answerer = _FakeAnswerer(response_text="hey @everyone")
    result = ask_response(_FakeIndex([_CLOSE_MATCH]), answerer, "How bulky is Gyarados?")
    assert result["answer"] == "hey @everyone"
    assert answerer.calls[0][1] == "Gyarados base HP: 95."


def test_guarded_structured_ask_wraps_context_keeps_chunk_ids_and_filters_the_answer():
    answerer = _StructuredAnswerer([_json(answer="95 HP @everyone")])
    result = ask_response(_FakeIndex([_CLOSE_MATCH]), answerer, "How bulky is Gyarados?",
                          structured=True, guardrails=True)

    context = answerer.calls[0]["context"]
    assert "<retrieved_context>" in context and "[Gyarados-stats] Gyarados base HP: 95." in context
    assert "@everyone" not in result["answer"]
    assert result["structured_status"] == "ok"


def test_guarded_structured_ask_still_rejects_a_spoofed_citation_id():
    answerer = _StructuredAnswerer([_json(citations=("Mewtwo-stats",)), _json(citations=("Mewtwo-stats",))])
    result = ask_response(_FakeIndex([_CLOSE_MATCH]), answerer, "How bulky is Gyarados?",
                          structured=True, guardrails=True)
    assert result["structured_status"] == "fallback"
