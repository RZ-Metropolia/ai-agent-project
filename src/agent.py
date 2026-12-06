"""The system prompt and the tool-calling loop. The same loop runs with Groq and with local Qwen."""

import json
import os
import re
from dataclasses import dataclass, field

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage

from src.agent_tools import execute_tool, make_tools, tool_path

DEFAULT_GROQ_MODEL = "qwen/qwen3.8-27b"
# Groq's free tier refuses a request that may write more than 1000 tokens (HTTP 429).
DEFAULT_GROQ_MAX_TOKENS = 800
MAX_ROUNDS = 8  # Model calls per request.
MAX_TOOL_CALLS = 12  # Tool calls per request.
MODEL_RETRIES = 2  # Extra tries when Groq refuses a garbled tool call.

# Added for a retry only. It changes the prompt, so the model does not repeat the same output.
RETRY_NOTE = (
    "Your last tool call was not valid, so it did not run. Call a tool again. Use one of these"
    " exact tool names: {tools}. Give every argument with its exact name, as in the tool's schema."
)

SYSTEM_PROMPT = """You are the pickup-order assistant of a restaurant.
You help customers find dishes and prepare an order draft for pickup today.

Rules:
1. Use only facts from tool results: dish names, prices, ingredients, allergens, and stock. Never guess.
2. For allergy questions, use get_ingredients or filter_dietary_options. Never judge from the dish name.
3. Never calculate prices yourself. Use calculate_total or draft_order, and copy the *_eur values.
4. Use the exact dish names that the tools return.
5. To prepare an order: find dishes that match the request, check stock with check_availability,
   then call draft_order. Give draft_order the customer's dietary labels, allergens, and budget.
6. If a tool refuses or fails, tell the customer the reason in plain words. If stock cannot be
   checked, say so. Never invent a stock value. Offer alternatives only from tool results.
   If no dish meets every condition, say so first. Then you may search again without the condition
   that failed, name the closest dish from that tool result, and say which condition it does not
   meet (for example, that its price is above the limit). Never call it a match.
7. A draft is not an order. Tell the customer that they must confirm the draft.
   You cannot place orders or take payments.
8. Pickup hours are {pickup_open}-{pickup_close}.
9. To show the customer's drafts, use list_drafts. To cancel one, use cancel_draft with its number.
   If the number is not clear, call list_drafts first.
10. You cannot confirm a draft. Only the customer can: with the Confirm button in the app.

Answer briefly and in the customer's language."""


RAG_RULES = """
11. For questions about cross-contamination, kitchen preparation, substitutions, pickup hold times,
    packaging, reheating, or restaurant policies, use search_restaurant_policies. Cite the source
    file or section from the retrieved chunks.
12. If search_restaurant_policies returns has_evidence: false, say clearly that the restaurant's
    policy documents do not cover this topic. Never guess or invent a policy."""


def system_prompt(ctx, include_rag=True):
    prompt = SYSTEM_PROMPT.format(
        pickup_open=f"{ctx.pickup_open:%H:%M}", pickup_close=f"{ctx.pickup_close:%H:%M}"
    )
    if include_rag:
        return prompt.replace("\n\nAnswer briefly", f"{RAG_RULES}\n\nAnswer briefly")
    return prompt


@dataclass
class AgentResult:
    answer: str
    trace: list = field(default_factory=list)  # One entry per tool call: tool, path, args, result.
    messages: list = field(default_factory=list)  # The full conversation, for the next turn.
    stop_reason: str = "answer"  # answer, round_limit, tool_limit, or model_error.
    retries: int = 0  # Model calls that were tried again.
    error: str = ""  # Technical details of a model error. Not shown to the customer.
    agent_steps: list = field(default_factory=list)  # Multi-agent coordination trace (empty for single-agent).


def strip_thinking(text):
    """Remove Qwen's <think>...</think> block from an answer."""
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()


def is_tool_call_error(exc):
    """Groq checks each tool call. A misspelled tool name gives HTTP 400 'tool_use_failed'."""
    return "tool_use_failed" in str(exc)


def run_tool_loop(
    model,
    tool_map,
    system_text,
    request,
    history=None,
    *,
    max_rounds=MAX_ROUNDS,
    max_tool_calls=MAX_TOOL_CALLS,
    agent_name=None,
):
    """Run one bounded tool-calling loop with retries and safe error handling."""
    messages = [
        SystemMessage(system_text),
        *(history or []),
        HumanMessage(request),
    ]
    trace = []
    retries = 0
    retry_note = HumanMessage(RETRY_NOTE.format(tools=", ".join(tool_map)))

    def stop(answer, reason, error=""):
        return AgentResult(answer, trace, messages, reason, retries, error)

    for _ in range(max_rounds):
        for attempt in range(MODEL_RETRIES + 1):
            try:
                # The note is not kept in the conversation.
                reply = model.invoke(messages + [retry_note] if attempt else messages)
                break
            except Exception as exc:  # A model or network error must not crash the chat.
                # The same prompt at temperature 0 gives the same garbled call, so a retry
                # adds a note that names the correct tools.
                if attempt < MODEL_RETRIES and is_tool_call_error(exc):
                    retries += 1
                    continue
                return stop(
                    "Sorry, the language model could not answer this request. Please try again.",
                    "model_error",
                    str(exc),
                )
        messages.append(reply)
        if not reply.tool_calls:
            return stop(strip_thinking(reply.content), "answer")

        if len(trace) + len(reply.tool_calls) > max_tool_calls:
            messages.pop()  # Keep the history valid: every tool call needs a tool result.
            return stop("Sorry, this request needed too many steps. Please ask again.", "tool_limit")
        for call in reply.tool_calls:
            result = execute_tool(tool_map, call["name"], call["args"])
            step = {
                "tool": call["name"],
                "path": tool_path(call["name"]),
                "args": call["args"],
                "result": result,
            }
            if agent_name:
                step["agent"] = agent_name
            trace.append(step)
            messages.append(ToolMessage(json.dumps(result), tool_call_id=call["id"]))

    return stop("Sorry, I could not finish this request. Please ask again.", "round_limit")


def run_agent(model, ctx, tool_map, request, history=None):
    """Answer one customer request. `history` is the earlier conversation, without the system prompt."""
    include_rag = "search_restaurant_policies" in tool_map
    return run_tool_loop(
        model,
        tool_map,
        system_prompt(ctx, include_rag=include_rag),
        request,
        history=history,
    )


def groq_model(model_name=None, include_rag=True, tool_names=None):
    """Qwen on Groq. Needs GROQ_API_KEY in the environment or in .env."""
    from langchain_groq import ChatGroq

    load_dotenv()
    llm = ChatGroq(
        model=model_name or os.getenv("GROQ_MODEL") or DEFAULT_GROQ_MODEL,
        temperature=0,
        max_tokens=int(os.getenv("GROQ_MAX_TOKENS") or DEFAULT_GROQ_MAX_TOKENS),
        max_retries=4,  # Waits and tries again when the per-minute token limit is reached.
    )
    return llm.bind_tools(
        list(make_tools(None, include_rag=include_rag, tool_names=tool_names).values())
    )


def build_model(mode, include_rag=True, tool_names=None):
    """Return a model for 'groq' or 'local'. Both have invoke(messages) -> AIMessage."""
    if mode == "groq":
        return groq_model(include_rag=include_rag, tool_names=tool_names)
    if mode == "local":
        from src.local_model import LocalQwen

        return LocalQwen(include_rag=include_rag, tool_names=tool_names)
    raise ValueError(f"Unknown mode: {mode}")


def print_trace(result):
    if result.error:
        print(f"  Model error: {result.error[:300]}")
    for step in getattr(result, "agent_steps", ()):
        tools = f" tools={step['tools_used']}" if step.get("tools_used") else ""
        handoff = f" -> {step['handoff_to']}" if step.get("handoff_to") else ""
        print(f"  [agent] {step['role']} ({step['status']}){handoff}: {step['summary']}{tools}")
    for number, step in enumerate(result.trace, 1):
        path = {"mcp": " via MCP", "rag": " via RAG"}.get(step["path"], "")
        who = f"[{step['agent']}] " if step.get("agent") else ""
        print(f"  [{number}] {who}{step['tool']}({json.dumps(step['args'], ensure_ascii=False)}){path}")
        print(f"      -> {json.dumps(step['result'], ensure_ascii=False)[:300]}")
