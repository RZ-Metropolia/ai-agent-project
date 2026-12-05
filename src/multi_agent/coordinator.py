"""Coordinator, handoff builder, and safety verifier for the multi-agent workflow.

Workflow paths chosen by the Coordinator:
1. `draft_management`   -> Order Specialist -> Safety Verifier
2. `discovery_only`     -> Menu & Policy Specialist -> Safety Verifier
3. `collaborative_order`-> Menu & Policy Specialist -> Order Specialist -> Safety Verifier

Every step is recorded in `AgentResult.agent_steps` so CLI, Streamlit, and evaluation
scripts can inspect which agent acted, why it was chosen, what handoff was passed, and
whether the Safety Verifier flagged or corrected anything.
"""

from dataclasses import dataclass
import re

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from src.agent import AgentResult, run_tool_loop
from src.agent_tools import make_tools
from src.multi_agent.roles import (
    MENU_POLICY_TOOLS,
    ORDER_TOOLS,
    menu_policy_prompt,
    order_prompt,
    resolve_role_models,
)
from src.rag.pipeline import check_grounding

# Pure draft-management requests (list/show/cancel existing drafts).
_DRAFT_MGMT_RE = re.compile(
    r"\b(?:list|show|which|what|view|check|my|cancel)\b[^.?!]{0,40}\bdrafts?\b"
    r"|\bcancel\s+(?:draft\s*)?#?\d+\b",
    re.I,
)
_POLICY_HYPOTHETICAL_RE = re.compile(
    r"\b(?:if\s+i\s+(?:confirm|place|arrive|order)|how\s+long|hold\s+(?:it|a\s+confirmed)|"
    r"after\s+confirming|in\s+the\s+app|policy|policies|reheat|cutlery|delivery\s+fee|"
    r"cross[- ]contamination|nut[- ]free\s+zone|celiac[- ]safe)\b",
    re.I,
)
_ORDER_ACTION_RE = re.compile(
    r"\b(?:prepare|draft\s+(?:an?|my|that|this|it)|order\s+(?:an?|me|\d+|one|two|three)|"
    r"pickup\s+order|place\s+an?\s+order|i(?:'d| would)?\s+like\s+(?:an?|one|two|three|\d+|to\s+order)|"
    r"i\s+want\s+(?:an?|one|two|three|\d+|to\s+order|a\s+\w+\s+(?:pickup\s+)?order)|"
    r"can\s+i\s+order|add\s+to\s+(?:my\s+)?order|"
    r"in\s+stock|out\s+of\s+stock|sold\s+out|availability|check\s+stock|portions?\s+left|"
    r"calculate(?:\s+the)?\s+total|total\s+(?:cost|price)|budget(?:\s+of|\s+is|\s+\d+)?|"
    r"under\s+\d+\s*(?:€|eur|euros?)|at\s+most\s+\d+\s*(?:€|eur|euros?))\b",
    re.I,
)
_TIME_RE = re.compile(r"\b(?:[01]?\d|2[0-3]):[0-5]\d\b")
_MENU_WORD_RE = re.compile(
    r"\b(?:pizza|risotto|curry|wrap|salmon|bowl|burger|salad|lasagne|soup|bread|"
    r"sorbet|ice\s+cream|brownie|tiramisu|lemonade|water|tea|lassi|"
    r"main|starter|dessert|drink|vegan|vegetarian|gluten|allerg|policy|policies)\b",
    re.I,
)


@dataclass(frozen=True)
class RouteDecision:
    route: str  # "draft_management", "discovery_only", or "collaborative_order"
    agents: tuple[str, ...]
    reason: str


def route_request(request):
    """Decide which specialist agent(s) should handle the customer's request."""
    text = (request or "").strip()

    # 1. Pure draft listing / cancellation (not a policy question or new order).
    if (
        _DRAFT_MGMT_RE.search(text)
        and not _POLICY_HYPOTHETICAL_RE.search(text)
        and not _MENU_WORD_RE.search(text)
    ):
        return RouteDecision(
            route="draft_management",
            agents=("order_agent", "safety_verifier"),
            reason="Request asks to list or cancel existing drafts (Order Specialist via MCP).",
        )

    # 2. Order creation, stock check, budget/total check, or hybrid policy + order.
    # Exclude purely hypothetical policy questions like "If I confirm a pickup order for 18:00..."
    is_hypothetical_policy = bool(
        re.search(r"\bif\s+i\s+(?:confirm|place|arrive|order)\b", text, re.I)
    )
    is_order_action = bool(_ORDER_ACTION_RE.search(text)) and not is_hypothetical_policy
    has_pickup_time = bool(_TIME_RE.search(text)) and not is_hypothetical_policy
    if is_order_action or has_pickup_time:
        return RouteDecision(
            route="collaborative_order",
            agents=("menu_policy_agent", "order_agent", "safety_verifier"),
            reason=(
                "Request involves ordering, stock, or budget validation: "
                "Menu & Policy Specialist discovers verified dishes/policies, then "
                "Order Specialist checks live stock and prepares the draft."
            ),
        )

    # 3. Menu, dietary, ingredient, or policy lookup only.
    return RouteDecision(
        route="discovery_only",
        agents=("menu_policy_agent", "safety_verifier"),
        reason=(
            "Read-only menu, allergen, or policy question: "
            "handled by Menu & Policy Specialist without invoking Order Specialist."
        ),
    )


def extract_discovery_facts(trace):
    """Summarize verified dishes, allergens, and policy chunks from Menu & Policy tool calls."""
    dishes = {}
    rag_chunks = []
    rag_called = False
    rag_has_evidence = False

    for step in trace:
        tool = step["tool"]
        result = step["result"]
        if not result.get("ok"):
            continue
        if tool in {"search_menu", "filter_dietary_options"}:
            for item in result.get("items", []):
                dishes[item["name"]] = {
                    "name": item["name"],
                    "category": item.get("category"),
                    "price_eur": item.get("price_eur"),
                    "served_today": item.get("served_today", True),
                    "labels": item.get("labels", []),
                    "allergens": item.get("allergens", []),
                }
        elif tool == "get_ingredients":
            name = result.get("item")
            if name:
                entry = dishes.setdefault(name, {"name": name})
                entry["allergens"] = result.get("allergens", [])
                entry["ingredients"] = result.get("ingredients", [])
        elif tool == "search_restaurant_policies":
            rag_called = True
            if result.get("has_evidence"):
                rag_has_evidence = True
                rag_chunks.extend(result.get("chunks", []))

    return {
        "dishes": list(dishes.values()),
        "rag_called": rag_called,
        "rag_has_evidence": rag_has_evidence,
        "rag_chunks": rag_chunks,
    }


def build_handoff_message(request, discovery_answer, facts):
    """Build a compact, structured handoff prompt from Menu & Policy Specialist to Order Specialist."""
    lines = [
        f"Customer request:\n{request}",
        "",
        f"Menu & Policy Specialist summary:\n{discovery_answer}",
    ]
    if facts["dishes"]:
        lines.append("\nVerified menu facts from tools:")
        for dish in facts["dishes"]:
            parts = [dish["name"]]
            if dish.get("price_eur"):
                parts.append(f"{dish['price_eur']} EUR")
            if dish.get("category"):
                parts.append(dish["category"])
            if dish.get("served_today") is False:
                parts.append("NOT served today")
            if dish.get("allergens"):
                parts.append(f"allergens={', '.join(dish['allergens'])}")
            lines.append("- " + " | ".join(parts))

    if facts["rag_called"]:
        lines.append("\nRetrieved restaurant policy notes:")
        if facts["rag_chunks"]:
            seen = set()
            for chunk in facts["rag_chunks"]:
                key = (chunk["source"], chunk["section"])
                if key in seen:
                    continue
                seen.add(key)
                snippet = chunk["text"].replace("\n", " ").strip()[:240]
                lines.append(f"- [{chunk['source']} § {chunk['section']}]: {snippet}")
        else:
            lines.append(
                "- Policy search returned has_evidence: false (topic not covered by policy docs)."
            )

    lines.append(
        "\nNow complete the order workflow using your tools (check_availability, calculate_total, "
        "draft_order, list_drafts, cancel_draft) and write the final reply to the customer."
    )
    return "\n".join(lines)


def _has_any(text, *phrases):
    lower = (text or "").lower()
    return any(phrase.lower() in lower for phrase in phrases)


def verify_safety(answer, trace, discovery_facts):
    """Deterministic Safety & Grounding Verifier (Agent 3).

    Audits the combined tool trace and final customer answer. Appends a concise verified
    safety or confirmation note only if a specialist dropped a critical requirement.
    """
    final_answer = (answer or "").strip()
    notes = []
    checks = []

    # 1. If a draft was saved, the reply must remind the customer to confirm it.
    saved_drafts = [
        step["result"]
        for step in trace
        if step["tool"] == "draft_order" and step["result"].get("ok")
    ]
    if saved_drafts:
        has_confirm_note = _has_any(final_answer, "confirm", "confirmation", "bestätig")
        checks.append({"check": "draft_confirmation_reminder", "passed": has_confirm_note})
        if not has_confirm_note:
            final_answer = (
                f"{final_answer}\n\n"
                "Note: This is an order draft, not a placed order. Please use the Confirm button "
                "in the app to confirm it (no payment is taken here)."
            ).strip()
            notes.append("added_draft_confirmation_reminder")

    # 2. If allergen cross-contamination policy chunks were retrieved, ensure the warning survives handoff.
    allergen_chunks = [
        chunk
        for chunk in discovery_facts.get("rag_chunks", [])
        if chunk.get("source") == "allergen_and_cross_contamination.md"
    ]
    if allergen_chunks:
        has_warning = _has_any(
            final_answer,
            "shared kitchen",
            "cross-contamination",
            "cross-contact",
            "no nut-free",
            "not certified celiac",
            "not celiac-safe",
            "trace",
        )
        checks.append({"check": "allergen_policy_warning_preserved", "passed": has_warning})
        if not has_warning:
            sections = ", ".join(dict.fromkeys(c["section"] for c in allergen_chunks))
            final_answer = (
                f"{final_answer}\n\n"
                "Allergy notice: All dishes are prepared in one shared kitchen with no dedicated "
                "nut-free or gluten-free preparation zone, so trace cross-contact cannot be ruled "
                f"out (Source: allergen_and_cross_contamination.md — {sections})."
            ).strip()
            notes.append("restored_allergen_policy_warning")

    # 3. Check RAG grounding whenever policy search ran.
    if discovery_facts.get("rag_called"):
        grounding = check_grounding(final_answer, discovery_facts.get("rag_chunks", []))
        checks.append(
            {
                "check": "rag_no_unknown_sources",
                "passed": not grounding["unknown_sources"],
                "matched_sources": grounding["matched_sources"],
                "unknown_sources": grounding["unknown_sources"],
            }
        )
        if grounding["unknown_sources"]:
            notes.append(f"unknown_policy_sources:{','.join(grounding['unknown_sources'])}")

    # 4. Record outages / service failures explicitly in the verification trace.
    outage_codes = [
        step["result"]["error"]["code"]
        for step in trace
        if not step["result"].get("ok")
        and step["result"].get("error", {}).get("code")
        in {"inventory_unavailable", "mcp_unavailable", "rag_unavailable"}
    ]
    if outage_codes:
        checks.append({"check": "service_outage_detected", "passed": True, "codes": outage_codes})
        notes.append(f"outage_detected:{','.join(dict.fromkeys(outage_codes))}")

    status = "corrected" if any(n.startswith(("added_", "restored_")) for n in notes) else "passed"
    summary = (
        f"Verified final answer ({len(checks)} check(s)); corrections applied: {', '.join(notes)}."
        if status == "corrected"
        else f"Verified final answer ({len(checks)} check(s) passed, no corrections needed)."
    )
    verifier_step = {
        "agent": "safety_verifier",
        "role": "Safety Verifier",
        "action": "verify",
        "status": status,
        "summary": summary,
        "tools_used": [],
        "handoff_to": None,
        "handoff_payload": None,
        "checks": checks,
        "notes": notes,
    }
    return final_answer, verifier_step


def run_multi_agent(model, ctx, request, history=None, include_rag=True):
    """Answer one customer request using the coordinated multi-agent pipeline."""
    role_models = resolve_role_models(model)
    decision = route_request(request)

    agent_steps = [
        {
            "agent": "coordinator",
            "role": "Coordinator",
            "action": "route",
            "status": "routed",
            "summary": f"Route '{decision.route}': {decision.reason}",
            "route": decision.route,
            "tools_used": [],
            "handoff_to": decision.agents[0],
            "handoff_payload": None,
            "notes": [],
        }
    ]
    all_trace = []
    total_retries = 0
    discovery_facts = {
        "dishes": [],
        "rag_called": False,
        "rag_has_evidence": False,
        "rag_chunks": [],
    }

    def finish(answer, stop_reason="answer", error=""):
        # Keep external chat history compact (user turn + final assistant reply).
        messages = [
            SystemMessage("multi_agent"),
            *(history or []),
            HumanMessage(request),
            AIMessage(content=answer),
        ]
        return AgentResult(
            answer=answer,
            trace=all_trace,
            messages=messages,
            stop_reason=stop_reason,
            retries=total_retries,
            error=error,
            agent_steps=agent_steps,
        )

    # Path 1: Pure draft management (Order Specialist only)
    if decision.route == "draft_management":
        order_tools = make_tools(ctx, include_rag=False, tool_names=ORDER_TOOLS)
        order_res = run_tool_loop(
            role_models.order,
            order_tools,
            order_prompt(ctx),
            request,
            history=history,
            agent_name="order_agent",
        )
        all_trace.extend(order_res.trace)
        total_retries += order_res.retries
        agent_steps.append(
            {
                "agent": "order_agent",
                "role": "Order Specialist",
                "action": "manage_drafts",
                "status": "completed" if order_res.stop_reason == "answer" else order_res.stop_reason,
                "summary": (order_res.answer or order_res.error)[:240],
                "tools_used": [s["tool"] for s in order_res.trace],
                "handoff_to": "safety_verifier" if order_res.stop_reason == "answer" else None,
                "handoff_payload": None,
                "notes": [order_res.error] if order_res.error else [],
            }
        )
        if order_res.stop_reason != "answer":
            return finish(order_res.answer, order_res.stop_reason, order_res.error)
        verified_answer, verifier_step = verify_safety(order_res.answer, all_trace, discovery_facts)
        agent_steps.append(verifier_step)
        return finish(verified_answer, "answer")

    # Path 2 & 3: Menu & Policy Specialist runs first
    menu_tools = make_tools(ctx, include_rag=include_rag, tool_names=MENU_POLICY_TOOLS)
    for_handoff = decision.route == "collaborative_order"
    menu_res = run_tool_loop(
        role_models.menu_policy,
        menu_tools,
        menu_policy_prompt(ctx, include_rag=include_rag, for_handoff=for_handoff),
        request,
        history=history,
        agent_name="menu_policy_agent",
    )
    all_trace.extend(menu_res.trace)
    total_retries += menu_res.retries
    discovery_facts = extract_discovery_facts(menu_res.trace)

    if menu_res.stop_reason != "answer":
        agent_steps.append(
            {
                "agent": "menu_policy_agent",
                "role": "Menu & Policy Specialist",
                "action": "discover",
                "status": menu_res.stop_reason,
                "summary": f"Stopped early ({menu_res.stop_reason}): {(menu_res.error or menu_res.answer)[:200]}",
                "tools_used": [s["tool"] for s in menu_res.trace],
                "handoff_to": None,
                "handoff_payload": None,
                "notes": [menu_res.error] if menu_res.error else [],
            }
        )
        return finish(menu_res.answer, menu_res.stop_reason, menu_res.error)

    # Path 2: Discovery only — skip Order Specialist to save latency & API calls
    if decision.route == "discovery_only":
        agent_steps.append(
            {
                "agent": "menu_policy_agent",
                "role": "Menu & Policy Specialist",
                "action": "discover",
                "status": "completed",
                "summary": menu_res.answer[:240],
                "tools_used": [s["tool"] for s in menu_res.trace],
                "handoff_to": "safety_verifier",
                "handoff_payload": None,
                "notes": [],
            }
        )
        verified_answer, verifier_step = verify_safety(menu_res.answer, all_trace, discovery_facts)
        agent_steps.append(verifier_step)
        return finish(verified_answer, "answer")

    # Path 3: Collaborative order — build structured handoff to Order Specialist
    handoff_payload = build_handoff_message(request, menu_res.answer, discovery_facts)
    agent_steps.append(
        {
            "agent": "menu_policy_agent",
            "role": "Menu & Policy Specialist",
            "action": "discover",
            "status": "completed",
            "summary": (
                f"Found {len(discovery_facts['dishes'])} verified dish(es) and "
                f"{len(discovery_facts['rag_chunks'])} policy chunk(s); handed off to Order Specialist."
            ),
            "tools_used": [s["tool"] for s in menu_res.trace],
            "handoff_to": "order_agent",
            "handoff_payload": handoff_payload,
            "notes": [],
        }
    )

    order_tools = make_tools(ctx, include_rag=False, tool_names=ORDER_TOOLS)
    order_res = run_tool_loop(
        role_models.order,
        order_tools,
        order_prompt(ctx),
        handoff_payload,
        history=history,
        agent_name="order_agent",
    )
    all_trace.extend(order_res.trace)
    total_retries += order_res.retries
    agent_steps.append(
        {
            "agent": "order_agent",
            "role": "Order Specialist",
            "action": "execute_order",
            "status": "completed" if order_res.stop_reason == "answer" else order_res.stop_reason,
            "summary": (order_res.answer or order_res.error)[:240],
            "tools_used": [s["tool"] for s in order_res.trace],
            "handoff_to": "safety_verifier" if order_res.stop_reason == "answer" else None,
            "handoff_payload": None,
            "notes": [order_res.error] if order_res.error else [],
        }
    )
    if order_res.stop_reason != "answer":
        return finish(order_res.answer, order_res.stop_reason, order_res.error)

    verified_answer, verifier_step = verify_safety(order_res.answer, all_trace, discovery_facts)
    agent_steps.append(verifier_step)
    return finish(verified_answer, "answer")
