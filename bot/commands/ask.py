import asyncio
from typing import Optional

from rag.answer import OFFLINE_MESSAGE
from rag.guardrails import filter_output, wrap_context
from rag.retrieve import build_context_block
from rag.structured import STATUS_FALLBACK, STATUS_OFFLINE, TEAM_CONTEXT_ID, answer_validated

GATE_MESSAGE = "I don't have solid information on that."

# Empirically tuned against the real embedding index (all-MiniLM-L6-v2) and
# the eval harness's 48-question golden set: every golden question's best
# match distance measured <= 1.3565 -- this is the hard, reproducible
# ceiling (re-derive it by running the golden set through
# build_context_block if the embedding model or Chroma's distance metric
# ever changes; see tests/test_eval_retrieval.py's
# test_golden_set_best_distances_stay_under_the_confidence_gate_threshold,
# which guards this automatically). A sample of out-of-domain questions
# ("What is the capital of France?", etc.) measured as low as ~1.42 in one
# sample, so the margin above 1.4 is thin, not a wide gap -- 1.4 was chosen
# to sit just above the golden set's ceiling, favoring never gating a real
# answerable question over catching every possible out-of-domain one.
DISTANCE_THRESHOLD = 1.4

# A real VGC question is a sentence or two; 500 characters is generous
# headroom above that. Rejecting anything longer before any embedding/LLM
# call runs guards the free-tier box against a pathological or malicious
# question wasting compute on a query nobody actually needs answered in
# full -- Discord's own slash-command string limit (6000 chars) is far too
# permissive to serve as this guard on its own.
MAX_QUESTION_LENGTH = 500


def _format_sources(sources: list) -> str:
    return ", ".join(f"{s['name']} ({s['chunk_type']})" for s in sources)


def _source_tag(source: dict) -> str:
    if source["chunk_type"] == "team":
        return source["name"]
    return f"{source['name']} \u2014 {source['chunk_type']}"


def format_ask_response(result: dict) -> str:
    """Render an ask_response()/ask_response_async() result dict as the
    final display text, with a trailing "Sources: ..." line when sources
    are present."""
    if not result["sources"]:
        return result["answer"]
    if result.get("structured"):
        return f"{result['answer']}\n\nSources: {', '.join(_source_tag(s) for s in result['sources'])}"
    return f"{result['answer']}\n\nSources: {_format_sources(result['sources'])}"


def _structured_response(
    answerer, question: str, context: dict, extra_context: Optional[str], guardrails: bool = False
) -> dict:
    allowed_ids = {chunk["id"] for chunk in context["retrieved_chunks"]}
    context_text = context["text"]
    if extra_context:
        context_text = f"[{TEAM_CONTEXT_ID}] {extra_context}\n\n{context_text}"
        allowed_ids.add(TEAM_CONTEXT_ID)
    if guardrails:
        context_text = wrap_context(context_text)

    outcome = answer_validated(answerer, question, context_text, allowed_ids)

    base = {
        "structured": True,
        "retrieved_chunks": context["retrieved_chunks"],
        "best_distance": context["best_distance"],
        "structured_status": outcome.status,
        "retry_count": outcome.retry_count,
        "failure_kinds": outcome.failure_kinds,
        "citations": [],
        "sources": [],
    }
    if outcome.status == STATUS_OFFLINE:
        return {**base, "answer": OFFLINE_MESSAGE}
    if outcome.status == STATUS_FALLBACK:
        return {**base, "answer": GATE_MESSAGE}

    source_by_id = {
        chunk["id"]: source for chunk, source in zip(context["retrieved_chunks"], context["sources"])
    }
    source_by_id[TEAM_CONTEXT_ID] = {"name": "Your team", "chunk_type": "team"}
    answer_text = filter_output(outcome.answer.answer) if guardrails else outcome.answer.answer
    if outcome.answer.insufficient_context:
        # "I don't know" is not grounded in anything, so don't dress it with sources.
        return {**base, "answer": answer_text}
    cited = list(dict.fromkeys(outcome.answer.citations))  # de-duplicate, keep order
    sources = [source_by_id[c] for c in cited if c in source_by_id]
    return {**base, "answer": answer_text, "citations": cited, "sources": sources}


def ask_response(
    index,
    answerer,
    question: str,
    records: Optional[list] = None,
    items: Optional[list] = None,
    n_results: int = 5,
    extra_context: Optional[str] = None,
    bm25_index=None,
    structured: bool = False,
    guardrails: bool = False,
) -> dict:
    if len(question) > MAX_QUESTION_LENGTH:
        return {
            "answer": f"That question is too long ({len(question)} characters) -- please keep it under {MAX_QUESTION_LENGTH}.",
            "sources": [],
            "retrieved_chunks": [],
            "best_distance": None,
        }

    context = build_context_block(
        index,
        question,
        records=records,
        items=items,
        n_results=n_results,
        bm25_index=bm25_index,
        with_chunk_ids=structured,
    )

    if not extra_context and (context["best_distance"] is None or context["best_distance"] > DISTANCE_THRESHOLD):
        return {
            "answer": GATE_MESSAGE,
            "sources": [],
            "retrieved_chunks": context["retrieved_chunks"],
            "best_distance": context["best_distance"],
        }

    if structured:
        return _structured_response(answerer, question, context, extra_context, guardrails)

    context_text = context["text"]
    if extra_context:
        context_text = f"{extra_context}\n\n{context_text}"
    if guardrails:
        context_text = wrap_context(context_text)

    answer = answerer.answer(question, context_text)
    if guardrails:
        answer = filter_output(answer)  # never alters OFFLINE_MESSAGE or GATE_MESSAGE
    if answer == OFFLINE_MESSAGE:
        return {
            "answer": answer,
            "sources": [],
            "retrieved_chunks": context["retrieved_chunks"],
            "best_distance": context["best_distance"],
        }

    return {
        "answer": answer,
        "sources": context["sources"],
        "retrieved_chunks": context["retrieved_chunks"],
        "best_distance": context["best_distance"],
    }


async def ask_response_async(
    index,
    answerer,
    question: str,
    records: Optional[list] = None,
    items: Optional[list] = None,
    n_results: int = 5,
    extra_context: Optional[str] = None,
    bm25_index=None,
    structured: bool = False,
    guardrails: bool = False,
) -> dict:
    """Run ask_response in a worker thread so the caller's event loop stays free.

    Both index.query (CPU-bound sentence-transformer encode) and
    answerer.answer (blocking network call) are synchronous; offloading the
    whole call keeps discord.py's event loop responsive during either one.
    """
    return await asyncio.to_thread(
        ask_response,
        index,
        answerer,
        question,
        records,
        items,
        n_results,
        extra_context,
        bm25_index,
        structured,
        guardrails,
    )
