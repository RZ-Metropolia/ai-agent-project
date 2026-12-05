"""Role definitions, scoped tool sets, and focused prompts for the multi-agent system.

The multi-agent workflow splits the assistant's 9 tools into two disjoint specialist roles
plus a deterministic coordinator and safety verifier:

1. Menu & Policy Specialist (`menu_policy_agent`) — read-only discovery tools:
   search_menu, filter_dietary_options, get_ingredients, search_restaurant_policies.
2. Order Specialist (`order_agent`) — stock, pricing, and draft tools (Python + MCP):
   check_availability, calculate_total, draft_order, list_drafts, cancel_draft.
"""

from dataclasses import dataclass

from src.agent import groq_model

MENU_POLICY_TOOLS = frozenset(
    {
        "search_menu",
        "filter_dietary_options",
        "get_ingredients",
        "search_restaurant_policies",
    }
)

ORDER_TOOLS = frozenset(
    {
        "check_availability",
        "calculate_total",
        "draft_order",
        "list_drafts",
        "cancel_draft",
    }
)

MENU_POLICY_PROMPT = """You are the Menu & Policy Specialist of a pickup-order restaurant assistant.
Your job is ONLY to look up dishes, check ingredients/allergens, and answer restaurant policy questions.
You do NOT check live stock, calculate totals, or create/cancel order drafts.

Rules:
1. Use only facts returned by your tools: dish names, prices, serving days, ingredients, allergens, and policies. Never guess.
2. For diet or allergy questions, always call filter_dietary_options or get_ingredients. Never judge from a dish name.
3. Always use exact dish names returned by the tools.
4. Pickup hours are {pickup_open}-{pickup_close}."""

MENU_POLICY_RAG_RULES = """
5. For questions about cross-contamination, celiac safety, substitutions, pickup hold times,
   post-confirmation cancellation, packaging, reheating, or restaurant policies, call
   search_restaurant_policies using a descriptive 3-6 word query (not a single word).
   Cite the returned source filename or section heading.
6. If search_restaurant_policies returns has_evidence: false, state clearly that the restaurant's
   policy documents do not cover that topic. Never guess or invent a policy."""

MENU_POLICY_HANDOFF_NOTE = """
You are preparing a brief handoff for the Order Specialist (who will check live stock and prepare any order draft).
List:
- Verified candidate dishes (exact names, prices in EUR, and whether served today) matching the customer's diet/allergens.
  If a requested dish is not served today or fails an allergy check, state that and list safe alternatives.
- Any relevant policy facts or allergy/cross-contamination warnings with their source filenames/sections.
Be concise and factual."""

MENU_POLICY_DIRECT_NOTE = "\n\nAnswer briefly and in the customer's language."

ORDER_PROMPT = """You are the Order Specialist of a pickup-order restaurant assistant.
You handle live stock checks, exact total calculations, order draft creation, and draft listing/cancellation.

Rules:
1. Use only verified dish names, prices, allergens, and policy notes from the Menu & Policy handoff or tool results. Never invent dishes, prices, or stock.
2. Never calculate prices yourself. Use calculate_total or draft_order and copy the *_eur values.
3. To prepare an order: check live stock with check_availability first, then call draft_order.
   Pass the customer's required_labels, excluded_allergens, and budget_eur to draft_order.
4. If a requested dish is sold out, insufficient in stock, not served today, or over budget, explain the exact reason in plain words.
   If the customer asked for an alternative and the handoff includes safe candidate dishes, check stock and draft a valid alternative.
5. If stock cannot be checked (inventory_unavailable) or a tool fails, state that clearly and never invent stock or claim a draft was saved.
6. A draft is not a placed order. Always tell the customer that they must confirm the draft with the Confirm button in the app, and that you cannot place orders or take payments.
7. Pickup hours are {pickup_open}-{pickup_close}.
8. To show or cancel drafts, use list_drafts and cancel_draft (call list_drafts first if the draft number is unclear).
9. Keep any allergy, cross-contamination, or policy answers and source citations from the Menu & Policy handoff in your final reply.

Answer briefly and in the customer's language."""


def menu_policy_prompt(ctx, include_rag=True, for_handoff=False):
    prompt = MENU_POLICY_PROMPT.format(
        pickup_open=f"{ctx.pickup_open:%H:%M}", pickup_close=f"{ctx.pickup_close:%H:%M}"
    )
    if include_rag:
        prompt += MENU_POLICY_RAG_RULES
    prompt += f"\n\n{MENU_POLICY_HANDOFF_NOTE}" if for_handoff else MENU_POLICY_DIRECT_NOTE
    return prompt


def order_prompt(ctx):
    return ORDER_PROMPT.format(
        pickup_open=f"{ctx.pickup_open:%H:%M}", pickup_close=f"{ctx.pickup_close:%H:%M}"
    )


@dataclass
class RoleModels:
    """Specialist models, each bound only to its own role's tool schemas."""

    menu_policy: object
    order: object


def build_multi_agent_models(mode, include_rag=True):
    """Build role-scoped models for 'groq' or 'local'."""
    if mode == "groq":
        return RoleModels(
            menu_policy=groq_model(include_rag=include_rag, tool_names=MENU_POLICY_TOOLS),
            order=groq_model(include_rag=False, tool_names=ORDER_TOOLS),
        )
    if mode == "local":
        from src.local_model import LocalQwen

        # Load the 4-bit weights once and share them across both specialist views.
        menu_model = LocalQwen(include_rag=include_rag, tool_names=MENU_POLICY_TOOLS)
        order_model = menu_model.with_tools(include_rag=False, tool_names=ORDER_TOOLS)
        return RoleModels(menu_policy=menu_model, order=order_model)
    raise ValueError(f"Unknown mode: {mode}")


def resolve_role_models(model):
    """Accept a RoleModels, a {'menu_policy', 'order'} dict, or a single model (for tests)."""
    if isinstance(model, RoleModels):
        return model
    if isinstance(model, dict):
        return RoleModels(menu_policy=model["menu_policy"], order=model["order"])
    return RoleModels(menu_policy=model, order=model)
