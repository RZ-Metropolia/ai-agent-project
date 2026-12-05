"""Logic behind the Streamlit page. It is kept apart from the page so that it can be unit tested."""

import json
import os
import uuid
from dataclasses import replace

from dotenv import load_dotenv

from src import mcp_client
from src.agent import DEFAULT_GROQ_MODEL, build_model, run_agent
from src.agent_tools import make_tools
from src.config import load_context
from src.inventory_client import InventoryClient
from src.multi_agent import build_multi_agent_models, run_multi_agent

EXAMPLE_REQUESTS = (
    "Prepare a vegetarian pickup order for one person at 18:30: one main course and one drink,"
    " with a total of at most 20 euros.",
    "Which main courses are both vegan and gluten-free today?",
    "Which drafts do I have?",
    "Do you have cross-contamination warnings for peanut allergies in the kitchen?",
    "I have a severe peanut allergy and want a vegan pickup order for 18:30 under 15 euros: one main"
    " and one drink. Also tell me if there is any peanut cross-contamination risk in the kitchen.",
)
STATUS_LABELS = {
    "awaiting_customer_confirmation": "Waiting for your confirmation",
    "confirmed": "Confirmed",
    "cancelled": "Cancelled",
}
PATH_LABELS = {"mcp": "MCP server", "rag": "RAG knowledge base", "direct": "Python tool"}
RESULT_PREVIEW_CHARS = 600


def new_session_id():
    return uuid.uuid4().hex


def build_context(inventory_url, session_id):
    """The tool context for one browser session, using the inventory API that the page started."""
    ctx = load_context()
    return replace(
        ctx,
        inventory=InventoryClient(inventory_url, timeout=ctx.inventory.timeout),
        session_id=session_id,
    )


def model_name():
    load_dotenv()
    return os.getenv("GROQ_MODEL") or DEFAULT_GROQ_MODEL


def load_model(include_rag=True, multi_agent=False):
    """Return (model, problem). Without a key there is no model, and `problem` says why."""
    load_dotenv()
    if not os.getenv("GROQ_API_KEY"):
        return None, "GROQ_API_KEY is not set. Copy .env.example to .env and add your Groq key."
    if multi_agent:
        return build_multi_agent_models("groq", include_rag=include_rag), None
    model = build_model("groq") if include_rag else build_model("groq", include_rag=False)
    return model, None


def ask(model, ctx, request, history, include_rag=True, multi_agent=False):
    """Run one customer request. Return the result and the history for the next request."""
    if multi_agent:
        result = run_multi_agent(model, ctx, request, history=history, include_rag=include_rag)
    else:
        result = run_agent(model, ctx, make_tools(ctx, include_rag=include_rag), request, history)
    return result, result.messages[1:]  # Without the system prompt.


def trace_rows(trace):
    """The tool calls of one answer, prepared for display."""
    rows = []
    for step in trace:
        result = step["result"]
        text = json.dumps(result, ensure_ascii=False)
        row = {
            "tool": step["tool"],
            "path": PATH_LABELS[step["path"]],
            "arguments": json.dumps(step["args"], ensure_ascii=False),
            "outcome": "ok" if result.get("ok") else result["error"]["code"],
            "result": text[:RESULT_PREVIEW_CHARS] + ("…" if len(text) > RESULT_PREVIEW_CHARS else ""),
        }
        if step.get("agent"):
            row["agent"] = step["agent"]
        rows.append(row)
    return rows


def coordination_rows(agent_steps):
    """Multi-agent coordination steps prepared for display in the Streamlit page."""
    rows = []
    for step in agent_steps or ():
        rows.append(
            {
                "role": step["role"],
                "status": step["status"],
                "summary": step["summary"],
                "tools": ", ".join(step.get("tools_used", [])) or "none",
                "handoff_to": step.get("handoff_to") or "",
            }
        )
    return rows


def failure_message(result):
    """One readable sentence for a refused call, with every listed problem."""
    problems = " ".join(problem["message"] for problem in result.get("problems", []))
    return f"{result['error']['message']} {problems}".strip()


def load_cart(ctx):
    """Return (drafts, problem) from the MCP server. The newest draft comes first."""
    result = mcp_client.list_drafts(ctx)
    if not result["ok"]:
        return [], failure_message(result)
    drafts = [
        {
            **draft,
            "status_label": STATUS_LABELS[draft["status"]],
            "can_change": draft["status"] == "awaiting_customer_confirmation",
        }
        for draft in reversed(result["drafts"])
    ]
    return drafts, None


def change_draft(ctx, action, draft_id):
    """Confirm or cancel a draft through the MCP server. Return (succeeded, message)."""
    call = {"confirm": mcp_client.confirm_draft, "cancel": mcp_client.cancel_draft}[action]
    result = call(ctx, draft_id)
    if result["ok"]:
        return True, result["message"]
    return False, failure_message(result)
