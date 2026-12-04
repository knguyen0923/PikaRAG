"""LangGraph version of the /analyze tool-calling loop (Phase 5, Option A).

Requires Python >= 3.10 (LangGraph's floor) -- NOT importable on the
project's default 3.9 environment, so nothing imports this module at
module level; bot.agentic loads it lazily behind ANALYZE_ENGINE=langgraph.

The graph mirrors OllamaAnswerer.answer_with_tools node-for-node so the two
engines can be compared fairly; the one intentional difference is `validate`,
which retries once when the model returns an empty answer (a measured
failure mode of qwen3.5:9b with default thinking)."""
import json
from typing import Callable, List, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from rag.answer import MALFORMED_TOOL_CALL_MESSAGE, OFFLINE_MESSAGE, TOOLS_SYSTEM_PROMPT

MAX_ROUNDS = 4
MAX_EMPTY_RETRIES = 1
FINAL_PROMPT = "Give your best final answer now, using the tool results above."
EMPTY_RETRY_PROMPT = "Your last reply was empty. Answer the question now, using the tool results above if any."


class AnalyzeState(TypedDict):
    messages: List[dict]
    pending_calls: List[dict]
    rounds: int
    empty_retries: int
    answer: Optional[str]


def build_analyze_graph(answerer, tools: list, tool_dispatch: dict, fallback: Callable[[], str],
                        max_rounds: int = MAX_ROUNDS):
    """`answerer` needs chat_step(messages, tools=None) -> Optional[dict];
    `fallback()` returns the plain-RAG answer used when a tool call is
    malformed (the native engine does this in bot.agentic)."""

    def call_model(state: AnalyzeState) -> dict:
        message = answerer.chat_step(state["messages"], tools=tools)
        if message is None:
            return {"answer": OFFLINE_MESSAGE}
        calls = message.get("tool_calls")
        if not calls:
            return {"answer": message.get("content") or ""}
        return {
            "messages": state["messages"] + [message],
            "pending_calls": calls,
            "rounds": state["rounds"] + 1,
        }

    def run_tools(state: AnalyzeState) -> dict:
        messages = list(state["messages"])
        for call in state["pending_calls"]:
            function = call.get("function") if isinstance(call, dict) else None
            if not isinstance(function, dict):
                return {"answer": MALFORMED_TOOL_CALL_MESSAGE}
            name = function.get("name")
            arguments = function.get("arguments")
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except json.JSONDecodeError:
                    return {"answer": MALFORMED_TOOL_CALL_MESSAGE}
            if name not in tool_dispatch or not isinstance(arguments, dict):
                return {"answer": MALFORMED_TOOL_CALL_MESSAGE}
            try:
                result = tool_dispatch[name](arguments)
            except (KeyError, TypeError, ValueError):
                return {"answer": MALFORMED_TOOL_CALL_MESSAGE}
            messages.append({"role": "tool", "content": str(result)})
        return {"messages": messages, "pending_calls": []}

    def force_final(state: AnalyzeState) -> dict:
        messages = state["messages"] + [{"role": "user", "content": FINAL_PROMPT}]
        message = answerer.chat_step(messages, tools=None)
        if message is None:
            return {"answer": OFFLINE_MESSAGE}
        return {"messages": messages, "answer": message.get("content") or ""}

    def validate(state: AnalyzeState) -> dict:
        if state["answer"].strip() or state["empty_retries"] >= MAX_EMPTY_RETRIES:
            return {}
        return {
            "answer": None,
            "empty_retries": state["empty_retries"] + 1,
            "messages": state["messages"] + [{"role": "user", "content": EMPTY_RETRY_PROMPT}],
        }

    def run_fallback(state: AnalyzeState) -> dict:
        return {"answer": fallback()}

    def after_model(state: AnalyzeState) -> str:
        return "validate" if state["answer"] is not None else "run_tools"

    def after_tools(state: AnalyzeState) -> str:
        if state["answer"] == MALFORMED_TOOL_CALL_MESSAGE:
            return "fallback"
        if state["rounds"] >= max_rounds:
            return "force_final"
        return "call_model"

    def after_validate(state: AnalyzeState) -> str:
        if state["answer"] is not None:
            return END
        # Past the round cap the retry must stay tool-free, like force_final.
        return "force_final" if state["rounds"] >= max_rounds else "call_model"

    graph = StateGraph(AnalyzeState)
    graph.add_node("call_model", call_model)
    graph.add_node("run_tools", run_tools)
    graph.add_node("force_final", force_final)
    graph.add_node("validate", validate)
    graph.add_node("fallback", run_fallback)
    graph.add_edge(START, "call_model")
    graph.add_conditional_edges("call_model", after_model, ["validate", "run_tools"])
    graph.add_conditional_edges("run_tools", after_tools, ["fallback", "force_final", "call_model"])
    graph.add_edge("force_final", "validate")
    graph.add_conditional_edges("validate", after_validate, ["call_model", "force_final", END])
    graph.add_edge("fallback", END)
    return graph.compile()


def run_analyze_graph(answerer, question: str, tools: list, tool_dispatch: dict, fallback: Callable[[], str],
                      history: Optional[list] = None, max_rounds: int = MAX_ROUNDS,
                      system_prompt: Optional[str] = None) -> str:
    messages = [{"role": "system", "content": system_prompt or TOOLS_SYSTEM_PROMPT}]
    if history:
        messages.extend(history)
    messages.append({"role": "user", "content": question})
    graph = build_analyze_graph(answerer, tools, tool_dispatch, fallback, max_rounds)
    final = graph.invoke(
        {"messages": messages, "pending_calls": [], "rounds": 0, "empty_retries": 0, "answer": None},
        {"recursion_limit": max(40, max_rounds * 4 + 8)},
    )
    return final["answer"]
