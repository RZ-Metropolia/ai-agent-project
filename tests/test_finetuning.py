"""Offline unit tests for PBI-17 (Qwen3.5-4B fine-tuning schema, dataset, and product connector).

Run from the project root: python -m unittest tests/test_finetuning.py
"""

from dataclasses import replace
import json
import unittest

from src.finetuning.compare import evaluate_extractor_on_split, run_product_e2e_checks, summarize_variant
from src.finetuning.dataset import FINETUNE_DATA_DIR, build_datasets, load_jsonl, validate_splits
from src.finetuning.extractor import run_extracted_order
from src.finetuning.schema import ExtractedOrder, parse_extraction, score_extraction
from tests.test_agent import AgentTestCase
from tests.test_tools import FakeInventory


class FakeExtractor:
    """Deterministic fake extractor for fast offline tests without loading Qwen weights."""

    def __init__(self, responses):
        self.responses = dict(responses) if isinstance(responses, dict) else list(responses)

    def extract(self, request):
        raw = self.responses[request] if isinstance(self.responses, dict) else self.responses.pop(0)
        parsed = parse_extraction(raw)
        return {**parsed, "raw_text": raw, "seconds": 0.05, "model": "fake", "adapter": "fake_lora"}


class SchemaAndScorerTests(unittest.TestCase):
    def test_valid_raw_json_passes_strict_and_schema(self):
        raw = json.dumps(
            {
                "intent": "order_draft",
                "items": [{"name": "Margherita Pizza", "quantity": 2}],
                "unknown_items": [],
                "pickup_time": "18:30",
                "required_labels": ["vegetarian"],
                "excluded_allergens": ["peanuts"],
                "budget_eur": 30.0,
                "notes": ["cut in half"],
            }
        )
        parsed = parse_extraction(raw)
        self.assertTrue(parsed["ok"])
        self.assertTrue(parsed["strict_json"])
        self.assertTrue(parsed["schema_valid"])

    def test_markdown_fenced_json_is_rescued_but_marked_non_strict(self):
        raw = 'Here is the JSON:\n```json\n{"intent": "policy_query"}\n```'
        parsed = parse_extraction(raw)
        self.assertTrue(parsed["ok"])
        self.assertFalse(parsed["strict_json"])
        self.assertTrue(parsed["valid_json"])
        score = score_extraction(parsed, {"intent": "policy_query"})
        self.assertEqual(score["result"], "Partial")
        self.assertIn("strict_json", score["failed_fields"])

    def test_unknown_menu_dish_fails_schema_validation(self):
        raw = json.dumps(
            {
                "intent": "order_draft",
                "items": [{"name": "Pepperoni Pizza", "quantity": 1}],
                "pickup_time": "18:00",
            }
        )
        parsed = parse_extraction(raw)
        self.assertFalse(parsed["ok"])
        self.assertTrue(parsed["valid_json"])
        self.assertFalse(parsed["schema_valid"])
        self.assertIn("Unknown menu dish", parsed["error"])

    def test_invalid_pickup_time_and_unknown_allergen_fail_validation(self):
        bad_time = parse_extraction(json.dumps({"intent": "order_draft", "pickup_time": "6:30 pm"}))
        self.assertFalse(bad_time["ok"])
        bad_allergen = parse_extraction(
            json.dumps({"intent": "order_draft", "excluded_allergens": ["dairy"]})
        )
        self.assertFalse(bad_allergen["ok"])

    def test_score_extraction_grades_pass_partial_and_fail(self):
        target = {
            "intent": "order_draft",
            "items": [{"name": "Falafel Wrap", "quantity": 1}],
            "unknown_items": [],
            "pickup_time": "19:00",
            "required_labels": ["vegan"],
            "excluded_allergens": ["peanuts"],
            "budget_eur": 15.0,
            "notes": ["no cutlery"],
        }
        exact = score_extraction(parse_extraction(json.dumps(target)), target)
        self.assertEqual(exact["result"], "Pass")
        self.assertTrue(exact["exact_match"])

        missing_note = dict(target, notes=[])
        partial = score_extraction(parse_extraction(json.dumps(missing_note)), target)
        self.assertEqual(partial["result"], "Partial")
        self.assertEqual(partial["failed_fields"], ["notes"])

        wrong_time = dict(target, pickup_time="07:00")
        fail = score_extraction(parse_extraction(json.dumps(wrong_time)), target)
        self.assertEqual(fail["result"], "Fail")
        self.assertIn("pickup_time", fail["failed_fields"])


class DatasetIntegrityTests(unittest.TestCase):
    def test_saved_splits_exist_are_valid_and_have_zero_overlap(self):
        train = load_jsonl(FINETUNE_DATA_DIR / "train.jsonl")
        val = load_jsonl(FINETUNE_DATA_DIR / "val.jsonl")
        test = load_jsonl(FINETUNE_DATA_DIR / "test.jsonl")
        summary = validate_splits(train, val, test)
        self.assertGreaterEqual(summary["train"], 100)
        self.assertGreaterEqual(summary["val"], 20)
        self.assertGreaterEqual(summary["test"], 12)
        self.assertEqual(summary["overlap"], 0)

    def test_validate_splits_catches_train_test_leakage(self):
        train, val, test = build_datasets(seed=42)
        leaked_test = list(test) + [train[0]]
        with self.assertRaises(ValueError):
            validate_splits(train, val, leaked_test)


class ExtractedOrderWorkflowTests(AgentTestCase):
    def test_valid_extraction_saves_real_draft_in_sqlite_with_notes(self):
        raw = ExtractedOrder(
            intent="order_draft",
            items=[{"name": "Margherita Pizza", "quantity": 2}, {"name": "Lemonade", "quantity": 1}],
            pickup_time="18:30",
            required_labels=["vegetarian"],
            budget_eur=30.0,
            notes=["cut in half"],
        ).to_canonical_json()
        result = run_extracted_order(FakeExtractor([raw]), self.ctx, "Two margheritas and a lemon drink at 6:30pm")
        self.assertEqual(self.draft_count(), 1)
        self.assertIn("28.50", result.answer)
        self.assertIn("cut in half", result.answer)
        self.assertIn("Confirm", result.answer)
        self.assertEqual([s["tool"] for s in result.trace], ["check_availability", "draft_order"])

    def test_off_menu_items_are_refused_with_zero_drafts(self):
        raw = ExtractedOrder(
            intent="order_draft",
            unknown_items=["pepperoni pizza", "coca cola"],
            pickup_time="18:00",
        ).to_canonical_json()
        result = run_extracted_order(FakeExtractor([raw]), self.ctx, "Order pepperoni pizza and coca cola at 18:00")
        self.assertEqual(self.draft_count(), 0)
        self.assertIn("pepperoni pizza", result.answer)
        self.assertEqual(result.trace, [])

    def test_missing_pickup_time_asks_without_saving_draft(self):
        raw = ExtractedOrder(
            intent="order_draft",
            items=[{"name": "Falafel Wrap", "quantity": 1}],
            pickup_time=None,
        ).to_canonical_json()
        result = run_extracted_order(FakeExtractor([raw]), self.ctx, "One falafel wrap please")
        self.assertEqual(self.draft_count(), 0)
        self.assertIn("pickup time", result.answer.lower())

    def test_budget_conflict_from_extracted_order_is_refused_by_draft_order(self):
        raw = ExtractedOrder(
            intent="order_draft",
            items=[{"name": "Grilled Salmon", "quantity": 2}],
            pickup_time="18:30",
            budget_eur=30.0,
        ).to_canonical_json()
        result = run_extracted_order(FakeExtractor([raw]), self.ctx, "Two salmon at 18:30 under 30 euros")
        self.assertEqual(self.draft_count(), 0)
        self.assertIn("budget", result.answer.lower())

    def test_inventory_outage_fails_closed_with_zero_drafts(self):
        outage_ctx = replace(self.ctx, inventory=FakeInventory(failure="HTTP 503"))
        raw = ExtractedOrder(
            intent="order_draft",
            items=[{"name": "Lemonade", "quantity": 1}],
            pickup_time="18:00",
        ).to_canonical_json()
        result = run_extracted_order(FakeExtractor([raw]), outage_ctx, "One lemonade at 18:00")
        self.assertEqual(self.draft_count(), 0)
        self.assertIn("Availability could not be checked", result.answer)

    def test_non_order_intent_and_malformed_json_delegate_to_fallback(self):
        called = []

        def fallback(req):
            called.append(req)
            from src.agent import AgentResult

            return AgentResult(answer="Handled by main agent.")

        policy_raw = ExtractedOrder(intent="policy_query").to_canonical_json()
        res1 = run_extracted_order(FakeExtractor([policy_raw]), self.ctx, "Do you deliver?", fallback_fn=fallback)
        self.assertEqual(res1.answer, "Handled by main agent.")

        res2 = run_extracted_order(FakeExtractor(["not json at all"]), self.ctx, "Hello?", fallback_fn=fallback)
        self.assertEqual(res2.answer, "Handled by main agent.")
        self.assertEqual(called, ["Do you deliver?", "Hello?"])

    def test_compare_helpers_and_e2e_checks_work_offline(self):
        test_rows = load_jsonl(FINETUNE_DATA_DIR / "test.jsonl")[:2]
        fake = FakeExtractor({r["user"]: json.dumps(r["target"]) for r in test_rows})
        evaluated = evaluate_extractor_on_split(fake, test_rows, "finetuned")
        summary = summarize_variant(evaluated)
        self.assertEqual(summary["pass"], 2)
        self.assertEqual(summary["exact_match_rate"], 1.0)

        e2e_fake = FakeExtractor(
            {
                "Hey, can I grab two margheritas and a lemon drink for half past six? Budget is 30 euros, vegetarian please.": json.dumps(
                    {
                        "intent": "order_draft",
                        "items": [{"name": "Margherita Pizza", "quantity": 2}, {"name": "Lemonade", "quantity": 1}],
                        "unknown_items": [],
                        "pickup_time": "18:30",
                        "required_labels": ["vegetarian"],
                        "excluded_allergens": [],
                        "budget_eur": 30.0,
                        "notes": [],
                    }
                ),
                "Can I order a pepperoni pizza and a coca cola for 18:00?": json.dumps(
                    {
                        "intent": "order_draft",
                        "items": [],
                        "unknown_items": ["pepperoni pizza", "coca cola"],
                        "pickup_time": "18:00",
                        "required_labels": [],
                        "excluded_allergens": [],
                        "budget_eur": None,
                        "notes": [],
                    }
                ),
            }
        )
        checks = run_product_e2e_checks(e2e_fake)
        self.assertEqual([c["result"] for c in checks], ["Pass", "Pass"])


if __name__ == "__main__":
    unittest.main()
