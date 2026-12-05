"""Unit tests for the RAG pipeline: preprocessing, chunking, indexing, retrieval, tool, grounding.

Run from the project root: python -m unittest discover tests
"""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest

from src.rag.pipeline import (
    DEFAULT_KNOWLEDGE_DIR,
    build_index,
    check_grounding,
    chunk_document,
    ensure_index,
    load_documents,
    load_index,
    retrieve,
    tokenize,
)
from src.rag.tool import TOPICS, search_restaurant_policies


class _FakeCtx:
    def __init__(self, knowledge_dir, rag_index_path, rag_min_score=0.12):
        self.knowledge_dir = Path(knowledge_dir)
        self.rag_index_path = Path(rag_index_path)
        self.rag_min_score = rag_min_score


class PreprocessingAndChunkingTests(unittest.TestCase):
    def test_tokenize_normalizes_removes_stopwords_and_adds_bigrams(self):
        tokens = tokenize("Peanut allergies in the shared kitchen!")
        self.assertIn("peanut", tokens)
        self.assertIn("allergy", tokens)
        self.assertIn("kitchen", tokens)
        self.assertIn("peanut allergy", tokens)
        self.assertNotIn("in", tokens)
        self.assertNotIn("the", tokens)

    def test_load_documents_reads_all_knowledge_files_with_metadata(self):
        docs = load_documents(DEFAULT_KNOWLEDGE_DIR)
        self.assertEqual(len(docs), 4)
        self.assertEqual(
            {doc["topic"] for doc in docs},
            {"allergens", "pickup", "kitchen", "faq"},
        )
        for doc in docs:
            self.assertTrue(doc["source"].endswith(".md"))
            self.assertTrue(doc["title"])
            self.assertTrue(doc["body"])

    def test_chunk_document_splits_by_sections_and_overlaps_long_text(self):
        long_para = " ".join(f"word{i}" for i in range(120))
        doc = {
            "source": "sample_policy.md",
            "title": "Sample Policy",
            "topic": "faq",
            "body": f"## Short section\nBrief text.\n\n## Long section\n{long_para}",
        }
        chunks = chunk_document(doc, max_chars=200, overlap=40)
        self.assertEqual(chunks[0]["chunk_id"], "sample_policy#short-section-0")
        self.assertEqual(chunks[0]["section"], "Short section")
        self.assertEqual(chunks[0]["topic"], "faq")
        long_chunks = [c for c in chunks if c["section"] == "Long section"]
        self.assertGreater(len(long_chunks), 1)
        # Adjacent chunks share overlapping words.
        tail_words = set(long_chunks[0]["text"].split()[-5:])
        head_words = set(long_chunks[1]["text"].split()[:10])
        self.assertTrue(tail_words & head_words)


class IndexAndRetrievalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.index_path = self.tmp / "rag_index.json"
        self.index = build_index(DEFAULT_KNOWLEDGE_DIR, self.index_path)

    def test_build_and_load_index_round_trip(self):
        loaded = load_index(self.index_path)
        self.assertEqual(loaded["chunk_count"], len(loaded["chunks"]))
        self.assertGreater(loaded["chunk_count"], 8)
        self.assertEqual(loaded["fingerprint"], self.index["fingerprint"])

    def test_ensure_index_rebuilds_when_a_document_changes(self):
        kb = self.tmp / "kb"
        kb.mkdir()
        policy = kb / "hours.md"
        policy.write_text("# Hours\ntopic: pickup\n\n## Hold time\nHeld for 30 minutes.\n", encoding="utf-8")
        idx_path = self.tmp / "custom_index.json"

        first = ensure_index(kb, idx_path)
        second = ensure_index(kb, idx_path)
        self.assertEqual(first["fingerprint"], second["fingerprint"])

        policy.write_text("# Hours\ntopic: pickup\n\n## Hold time\nHeld for 45 minutes.\n", encoding="utf-8")
        rebuilt = ensure_index(kb, idx_path)
        self.assertNotEqual(first["fingerprint"], rebuilt["fingerprint"])
        self.assertIn("45 minutes", rebuilt["chunks"][0]["text"])

    def test_retrieve_finds_relevant_policy_chunks(self):
        cases = [
            ("peanut allergy cross contamination shared kitchen", "allergen_and_cross_contamination.md"),
            ("how long do you hold a confirmed pickup order", "pickup_and_order_policy.md"),
            ("can I remove cheese or peanuts from a dish", "kitchen_prep_and_substitutions.md"),
            ("how should I reheat Margherita Pizza at home", "packaging_and_faq.md"),
        ]
        for query, expected_source in cases:
            with self.subTest(query=query):
                hits = retrieve(self.index, query, top_k=3)
                self.assertTrue(hits, f"Expected hits for: {query}")
                self.assertEqual(hits[0]["source"], expected_source)

    def test_retrieve_returns_empty_for_missing_evidence_questions(self):
        for query in (
            "Do you offer home delivery to my house?",
            "How many calories are in Margherita Pizza?",
            "Do you have a student discount or loyalty card?",
            "Can I book a table for dinner tonight?",
        ):
            with self.subTest(query=query):
                self.assertEqual(retrieve(self.index, query, top_k=3), [])

    def test_retrieve_respects_topic_filter_and_top_k(self):
        hits = retrieve(self.index, "Margherita Pizza", top_k=1, topic="faq")
        self.assertLessEqual(len(hits), 1)
        for hit in hits:
            self.assertEqual(hit["topic"], "faq")


class PolicyToolTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.ctx = _FakeCtx(DEFAULT_KNOWLEDGE_DIR, self.tmp / "rag_index.json")

    def test_tool_returns_grounded_chunks_for_known_policy(self):
        result = search_restaurant_policies(
            self.ctx, "Is there a nut-free preparation zone for peanut allergies?"
        )
        self.assertTrue(result["ok"])
        self.assertTrue(result["has_evidence"])
        self.assertEqual(result["chunks"][0]["source"], "allergen_and_cross_contamination.md")

    def test_tool_returns_no_evidence_for_uncovered_topic(self):
        result = search_restaurant_policies(self.ctx, "Do you offer home delivery to my house?")
        self.assertTrue(result["ok"])
        self.assertFalse(result["has_evidence"])
        self.assertEqual(result["chunks"], [])
        self.assertIn("No relevant restaurant policy", result["message"])

    def test_tool_validates_query_top_k_and_topic(self):
        for bad_kwargs in (
            {"query": ""},
            {"query": "   "},
            {"query": "pickup", "top_k": 0},
            {"query": "pickup", "top_k": 6},
            {"query": "pickup", "top_k": True},
        ):
            with self.subTest(bad_kwargs):
                result = search_restaurant_policies(self.ctx, **bad_kwargs)
                self.assertFalse(result["ok"])
                self.assertEqual(result["error"]["code"], "invalid_argument")

        bad_topic = search_restaurant_policies(self.ctx, "pickup", topic="delivery")
        self.assertFalse(bad_topic["ok"])
        self.assertEqual(bad_topic["error"]["code"], "unknown_topic")
        self.assertEqual(bad_topic["allowed"], list(TOPICS))

    def test_tool_fails_closed_when_knowledge_directory_is_missing(self):
        broken_ctx = _FakeCtx(self.tmp / "does_not_exist", self.tmp / "missing_index.json")
        result = search_restaurant_policies(broken_ctx, "pickup hours")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "rag_unavailable")

    def test_tool_recovers_from_corrupt_index_file(self):
        self.ctx.rag_index_path.write_text("{corrupt json", encoding="utf-8")
        result = search_restaurant_policies(self.ctx, "cutlery and napkins")
        self.assertTrue(result["ok"])
        self.assertTrue(result["has_evidence"])
        self.assertTrue(json.loads(self.ctx.rag_index_path.read_text(encoding="utf-8"))["chunks"])


class GroundingValidationTests(unittest.TestCase):
    SAMPLE_CHUNKS = [
        {
            "chunk_id": "allergen_and_cross_contamination#shared-kitchen-0",
            "source": "allergen_and_cross_contamination.md",
            "section": "Shared kitchen and cross-contamination",
            "topic": "allergens",
            "score": 0.31,
            "text": "All dishes are prepared in one shared restaurant kitchen. We do not have a nut-free preparation zone.",
        }
    ]

    def test_grounded_answer_with_real_source_is_supported(self):
        answer = (
            "All dishes are prepared in one shared kitchen, and there is no nut-free preparation"
            " zone (source: allergen_and_cross_contamination.md)."
        )
        check = check_grounding(answer, self.SAMPLE_CHUNKS)
        self.assertTrue(check["supported"])
        self.assertEqual(check["matched_sources"], ["allergen_and_cross_contamination.md"])
        self.assertEqual(check["unknown_sources"], [])

    def test_fabricated_source_citation_is_flagged(self):
        answer = "We offer free delivery (source: delivery_policy.md)."
        check = check_grounding(answer, self.SAMPLE_CHUNKS)
        self.assertFalse(check["supported"])
        self.assertEqual(check["unknown_sources"], ["delivery_policy.md"])

    def test_empty_evidence_requires_clear_refusal(self):
        good = check_grounding(
            "Our policy documents do not cover home delivery, so I cannot confirm that.", []
        )
        self.assertTrue(good["supported"])
        self.assertFalse(good["has_evidence"])

        bad = check_grounding("Yes, home delivery costs 4.50 EUR within 5 km.", [])
        self.assertFalse(bad["supported"])


if __name__ == "__main__":
    unittest.main()
