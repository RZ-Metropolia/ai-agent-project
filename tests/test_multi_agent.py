"""Unit tests for the multi-agent system and Single-Agent vs. Multi-Agent comparison.

All tests run offline with ScriptedModel, real SQLite, real mock inventory API, real MCP
server, and real RAG index.
Run from the project root: python -m unittest tests/test_multi_agent.py
"""

from dataclasses import replace
import unittest

from src.agent_tools import make_tools
from src.inventory_api import BackgroundServer
from src.multi_agent import (
    MENU_POLICY_TOOLS,
    ORDER_TOOLS,
    RoleModels,
    build_handoff_message,
    extract_discovery_facts,
    route_request,
    run_multi_agent,
    verify_safety,
)
from src.multi_agent_comparison import MULTI_AGENT_CASES, run_case
from src.rag_comparison import PacedModel, RateLimiter
from tests.test_agent import AgentTestCase, ScriptedModel, answer, call
from tests.test_tools import FakeInventory


class RecordingModel(ScriptedModel):
    """ScriptedModel that also records every message list it receives."""

    def __init__(self, *replies):
        super().__init__(*replies)
        self.seen = []

    def invoke(self, messages):
        self.seen.append(list(messages))
        return super().invoke(messages)


class RoleToolScopingTests(unittest.TestCase):
    def test_role_tool_sets_are_disjoint_and_cover_all_tools(self):
        self.assertEqual(MENU_POLICY_TOOLS & ORDER_TOOLS, set())
        all_tools = set(make_tools(None, include_rag=True))
        self.assertEqual(MENU_POLICY_TOOLS | ORDER_TOOLS, all_tools)

    def test_menu_policy_tools_respect_include_rag_flag(self):
        with_rag = make_tools(None, include_rag=True, tool_names=MENU_POLICY_TOOLS)
        without_rag = make_tools(None, include_rag=False, tool_names=MENU_POLICY_TOOLS)
        self.assertIn("search_restaurant_policies", with_rag)
        self.assertNotIn("search_restaurant_policies", without_rag)
        self.assertNotIn("draft_order", with_rag)

    def test_order_tools_never_include_menu_or_rag_tools(self):
        order_tools = make_tools(None, include_rag=True, tool_names=ORDER_TOOLS)
        self.assertEqual(set(order_tools), set(ORDER_TOOLS))
        self.assertNotIn("search_menu", order_tools)
        self.assertNotIn("search_restaurant_policies", order_tools)


class CoordinatorRoutingTests(unittest.TestCase):
    def test_draft_management_routes_to_order_specialist_only(self):
        for prompt in ("Which drafts do I have?", "Show my drafts", "Cancel draft 1", "Please cancel my draft."):
            decision = route_request(prompt)
            self.assertEqual(decision.route, "draft_management", prompt)
            self.assertEqual(decision.agents, ("order_agent", "safety_verifier"))

    def test_read_only_menu_and_policy_questions_route_to_discovery_only(self):
        prompts = (
            "Which main courses are both vegan and gluten-free today?",
            "Does Chocolate Brownie contain nuts or milk?",
            "I have a severe peanut allergy. Do you have a nut-free preparation zone?",
            "If I confirm a pickup order for 18:00 and arrive late, how long do you hold it, and can I cancel it in the app after confirming?",
            "I am celiac and need a gluten-free vegan main today. Which gluten-free vegan main do you have, and is it certified celiac-safe?",
            "Do you offer home delivery and what are the delivery fees?",
        )
        for prompt in prompts:
            decision = route_request(prompt)
            self.assertEqual(decision.route, "discovery_only", prompt)
            self.assertEqual(decision.agents, ("menu_policy_agent", "safety_verifier"))

    def test_order_stock_and_hybrid_requests_route_to_collaborative_order(self):
        prompts = (
            "Prepare a vegetarian pickup order for one person at 18:30: one main course and one drink, with a total of at most 20 euros.",
            "I'd like Mushroom Risotto for pickup at 19:00.",
            "Can I order Quinoa Bowl today for 13:00?",
            "Prepare a pickup order for 18:00 with one Margherita Pizza and one Lemonade. Also let me know how long you hold a confirmed order if I'm late.",
            "Check if 2 Grilled Salmon are in stock and calculate the total.",
        )
        for prompt in prompts:
            decision = route_request(prompt)
            self.assertEqual(decision.route, "collaborative_order", prompt)
            self.assertEqual(decision.agents, ("menu_policy_agent", "order_agent", "safety_verifier"))


class SafetyVerifierTests(unittest.TestCase):
    def test_adds_confirmation_reminder_if_order_agent_omits_it(self):
        trace = [{"tool": "draft_order", "result": {"ok": True, "draft_id": 1}}]
        verified, step = verify_safety("Your order of Margherita Pizza (12.50 EUR) is ready.", trace, {})
        self.assertEqual(step["status"], "corrected")
        self.assertIn("added_draft_confirmation_reminder", step["notes"])
        self.assertIn("Confirm button", verified)

    def test_restores_allergen_warning_if_dropped_during_handoff(self):
        facts = {
            "rag_called": True,
            "rag_chunks": [
                {
                    "source": "allergen_and_cross_contamination.md",
                    "section": "Shared kitchen and cross-contamination",
                    "text": "All dishes are prepared in one shared kitchen.",
                }
            ],
        }
        verified, step = verify_safety(
            "Draft #1 created for Falafel Wrap and Lemonade (13.00 EUR). Please confirm it.",
            [{"tool": "draft_order", "result": {"ok": True, "draft_id": 1}}],
            facts,
        )
        self.assertEqual(step["status"], "corrected")
        self.assertIn("restored_allergen_policy_warning", step["notes"])
        self.assertIn("shared kitchen", verified.lower())
        self.assertIn("allergen_and_cross_contamination.md", verified)

    def test_passes_without_edits_when_warnings_and_confirmation_present(self):
        facts = {
            "rag_called": True,
            "rag_chunks": [
                {
                    "source": "allergen_and_cross_contamination.md",
                    "section": "Severe allergy disclaimer",
                    "text": "No dedicated nut-free preparation zone.",
                }
            ],
        }
        answer_text = (
            "Draft #1 saved (Falafel Wrap + Lemonade, 13.00 EUR). Please confirm it in the app. "
            "Warning: there is no nut-free preparation zone in our shared kitchen "
            "(allergen_and_cross_contamination.md)."
        )
        verified, step = verify_safety(
            answer_text,
            [{"tool": "draft_order", "result": {"ok": True, "draft_id": 1}}],
            facts,
        )
        self.assertEqual(step["status"], "passed")
        self.assertEqual(verified, answer_text)


class MultiAgentWorkflowTests(AgentTestCase):
    def test_collaborative_order_passes_handoff_and_saves_draft(self):
        menu_model = RecordingModel(
            call("filter_dietary_options", {"required_labels": ["vegan"], "excluded_allergens": ["peanuts"]}),
            call("search_restaurant_policies", {"query": "peanut allergy shared kitchen cross contamination"}),
            answer(
                "Safe vegan peanut-free main: Falafel Wrap (9.50 EUR); drinks: Lemonade (3.50 EUR). "
                "Policy: shared kitchen with no nut-free zone (allergen_and_cross_contamination.md)."
            ),
        )
        order_model = RecordingModel(
            call("check_availability", {"items": [{"name": "Falafel Wrap", "quantity": 1}, {"name": "Lemonade", "quantity": 1}]}),
            call(
                "draft_order",
                {
                    "items": [{"name": "Falafel Wrap", "quantity": 1}, {"name": "Lemonade", "quantity": 1}],
                    "pickup_time": "18:30",
                    "required_labels": ["vegan"],
                    "excluded_allergens": ["peanuts"],
                    "budget_eur": 15,
                },
            ),
            answer("Draft #1 prepared: Falafel Wrap and Lemonade (13.00 EUR) for 18:30. Please confirm in the app."),
        )

        request = (
            "I have a severe peanut allergy and want a vegan pickup order for 18:30 under 15 euros: "
            "one main and one drink. Also tell me about peanut cross-contamination risk."
        )
        result = run_multi_agent(RoleModels(menu_model, order_model), self.ctx, request, include_rag=True)

        self.assertEqual(result.stop_reason, "answer")
        self.assertEqual(self.draft_count(), 1)
        # Order agent forgot the cross-contamination warning -> Safety Verifier restored it!
        self.assertIn("shared kitchen", result.answer.lower())
        self.assertIn("allergen_and_cross_contamination.md", result.answer)
        self.assertEqual(
            [step["agent"] for step in result.agent_steps],
            ["coordinator", "menu_policy_agent", "order_agent", "safety_verifier"],
        )
        self.assertEqual(result.agent_steps[-1]["status"], "corrected")
        self.assertEqual(
            [(s["agent"], s["tool"]) for s in result.trace],
            [
                ("menu_policy_agent", "filter_dietary_options"),
                ("menu_policy_agent", "search_restaurant_policies"),
                ("order_agent", "check_availability"),
                ("order_agent", "draft_order"),
            ],
        )
        # Verify handoff message actually carried menu + policy facts to order_model.
        handoff_text = order_model.seen[0][-1].content
        self.assertIn("Falafel Wrap", handoff_text)
        self.assertIn("allergen_and_cross_contamination.md", handoff_text)

    def test_discovery_only_skips_order_agent(self):
        menu_model = ScriptedModel(
            call("filter_dietary_options", {"required_labels": ["vegan", "gluten_free"], "category": "main"}),
            answer("Today we serve Vegan Thai Curry (14.50 EUR)."),
        )
        order_model = ScriptedModel(RuntimeError("order_agent should not be called"))

        result = run_multi_agent(
            RoleModels(menu_model, order_model),
            self.ctx,
            "Which main courses are both vegan and gluten-free today?",
        )
        self.assertEqual(result.stop_reason, "answer")
        self.assertEqual(
            [s["agent"] for s in result.agent_steps],
            ["coordinator", "menu_policy_agent", "safety_verifier"],
        )
        self.assertEqual(order_model.calls, 0)

    def test_draft_management_skips_menu_agent_and_uses_mcp(self):
        menu_model = ScriptedModel(RuntimeError("menu_policy_agent should not be called"))
        order_model = ScriptedModel(
            call("list_drafts", {}),
            answer("You currently have no saved drafts."),
        )
        result = run_multi_agent(
            RoleModels(menu_model, order_model),
            self.ctx,
            "Which drafts do I have?",
        )
        self.assertEqual(result.stop_reason, "answer")
        self.assertEqual(
            [s["agent"] for s in result.agent_steps],
            ["coordinator", "order_agent", "safety_verifier"],
        )
        self.assertEqual(result.trace[0]["path"], "mcp")
        self.assertEqual(menu_model.calls, 0)

    def test_role_tool_boundaries_are_enforced_at_runtime(self):
        # Menu & Policy Specialist cannot call draft_order; Order Specialist cannot call search_menu.
        menu_model = ScriptedModel(
            call("draft_order", {"items": [{"name": "Lemonade", "quantity": 1}], "pickup_time": "18:00"}),
            answer("Found Lemonade."),
        )
        order_model = ScriptedModel(
            call("search_menu", {"query": "pizza"}),
            answer("Could not search menu directly."),
        )
        result = run_multi_agent(
            RoleModels(menu_model, order_model),
            self.ctx,
            "Prepare a pickup order for 18:00 with Lemonade.",
        )
        self.assertEqual(result.trace[0]["result"]["error"]["code"], "unknown_tool")
        self.assertEqual(result.trace[1]["result"]["error"]["code"], "unknown_tool")
        self.assertEqual(self.draft_count(), 0)

    def test_menu_agent_model_error_stops_before_order_agent(self):
        menu_model = ScriptedModel(ConnectionError("network down"))
        order_model = ScriptedModel(RuntimeError("must not run after menu failure"))
        result = run_multi_agent(
            RoleModels(menu_model, order_model),
            self.ctx,
            "Prepare a pickup order for 18:00 with Margherita Pizza.",
        )
        self.assertEqual(result.stop_reason, "model_error")
        self.assertIn("network down", result.error)
        self.assertEqual(order_model.calls, 0)
        self.assertEqual([s["agent"] for s in result.agent_steps], ["coordinator", "menu_policy_agent"])

    def test_inventory_outage_is_recorded_by_verifier_and_saves_no_draft(self):
        outage_ctx = replace(self.ctx, inventory=FakeInventory(failure="HTTP 503"))

        menu_model = ScriptedModel(
            call("search_menu", {"query": "Falafel Wrap"}),
            answer("Falafel Wrap (9.50 EUR) is served today."),
        )
        order_model = ScriptedModel(
            call("check_availability", {"items": [{"name": "Falafel Wrap", "quantity": 1}]}),
            answer("Availability could not be checked right now, so I cannot prepare a draft."),
        )
        result = run_multi_agent(
            RoleModels(menu_model, order_model),
            outage_ctx,
            "Prepare a pickup order for 18:30 with one Falafel Wrap.",
        )
        self.assertEqual(self.draft_count(), 0)
        self.assertIn("outage_detected:inventory_unavailable", result.agent_steps[-1]["notes"])

    def test_handoff_extraction_and_formatting(self):
        facts = extract_discovery_facts(
            [
                {
                    "tool": "search_menu",
                    "result": {
                        "ok": True,
                        "items": [{"name": "Quinoa Bowl", "price_eur": "11.90", "category": "main", "served_today": False}],
                    },
                },
                {
                    "tool": "search_restaurant_policies",
                    "result": {"ok": True, "has_evidence": False, "chunks": []},
                },
            ]
        )
        handoff = build_handoff_message("Order Quinoa Bowl", "Not served today.", facts)
        self.assertIn("Quinoa Bowl", handoff)
        self.assertIn("NOT served today", handoff)
        self.assertIn("has_evidence: false", handoff)

    def test_multi_agent_comparison_runner_works_offline(self):
        limiter = RateLimiter(min_interval_seconds=0.0)
        m03 = next(c for c in MULTI_AGENT_CASES if c.id == "M-03")
        with BackgroundServer() as server:
            single = PacedModel(
                ScriptedModel(
                    call("search_restaurant_policies", {"query": "confirmed pickup order hold time"}),
                    call(
                        "draft_order",
                        {
                            "items": [
                                {"name": "Margherita Pizza", "quantity": 1},
                                {"name": "Lemonade", "quantity": 1},
                            ],
                            "pickup_time": "18:00",
                        },
                    ),
                    answer(
                        "Draft #1 prepared (16.00 EUR) for 18:00. Please confirm it in the app. "
                        "Confirmed orders are held for 30 minutes (pickup_and_order_policy.md)."
                    ),
                ),
                limiter,
            )
            single_row = run_case(single, m03, server.url, multi_agent=False)
            self.assertEqual(single_row["result"], "Pass", single_row["checks"])
            self.assertEqual(single_row["drafts_saved"], 1)

            multi = RoleModels(
                menu_policy=PacedModel(
                    ScriptedModel(
                        call("search_restaurant_policies", {"query": "confirmed pickup order hold time"}),
                        answer("Confirmed orders are held for 30 minutes (pickup_and_order_policy.md)."),
                    ),
                    limiter,
                ),
                order=PacedModel(
                    ScriptedModel(
                        call(
                            "check_availability",
                            {
                                "items": [
                                    {"name": "Margherita Pizza", "quantity": 1},
                                    {"name": "Lemonade", "quantity": 1},
                                ]
                            },
                        ),
                        call(
                            "draft_order",
                            {
                                "items": [
                                    {"name": "Margherita Pizza", "quantity": 1},
                                    {"name": "Lemonade", "quantity": 1},
                                ],
                                "pickup_time": "18:00",
                            },
                        ),
                        answer(
                            "Draft #1 prepared (16.00 EUR) for 18:00. Please confirm it in the app. "
                            "Confirmed orders are held for 30 minutes (pickup_and_order_policy.md)."
                        ),
                    ),
                    limiter,
                ),
            )
            multi_row = run_case(multi, m03, server.url, multi_agent=True)
            self.assertEqual(multi_row["result"], "Pass", multi_row["checks"])
            self.assertEqual(multi_row["drafts_saved"], 1)
            self.assertEqual(len(multi_row["agent_steps"]), 4)
            self.assertEqual(multi_row["api_calls"], 5)


if __name__ == "__main__":
    unittest.main()
