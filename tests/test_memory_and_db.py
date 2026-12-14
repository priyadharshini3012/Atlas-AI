"""Unit tests for SQLite persistence and conversational memory retrieval."""

import tempfile
import unittest
from pathlib import Path

from backend.database import Database
from backend.memory import MemoryManager, extract_keywords


class TestMemoryAndDatabase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp_dir.name) / "memory_test.db")

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_keyword_extraction_filters_stop_words(self) -> None:
        keywords = extract_keywords("What are the latest solid-state battery breakthroughs in 2026?")
        self.assertIn("solid-state", keywords)
        self.assertIn("battery", keywords)
        self.assertNotIn("what", keywords)

    def test_cross_conversation_and_session_memory_retrieval(self) -> None:
        conv1 = self.db.create_conversation("Past Battery Thread")
        self.db.add_message(
            conv1["id"],
            "user",
            "What energy density do Toyota solid-state prototypes target?",
        )
        self.db.add_message(
            conv1["id"],
            "assistant",
            "Reports cite roughly 400 Wh/kg for prototype solid-state cells.",
        )

        conv2 = self.db.create_conversation("Follow-up Thread")
        sess = self.db.create_research_session(conv2["id"], "Compare LFP batteries")
        self.db.replace_evidence_claims(
            sess["id"],
            [
                {
                    "claim_text": "LFP cells trade peak energy density for cycle life.",
                    "verification_status": "Supported",
                    "supporting_urls": [],
                    "contradicting_urls": [],
                    "analysis_note": "Verified previously",
                }
            ],
        )
        self.db.add_search_history(
            research_session_id=sess["id"],
            conversation_id=conv2["id"],
            iteration=1,
            query="LFP battery cycle life",
            normalized_query="lfp battery cycle life",
            results=[],
        )

        memory = MemoryManager(self.db)
        ctx = memory.build_context(
            conversation_id=conv2["id"],
            user_query="How do solid-state prototypes compare to LFP?",
        )

        self.assertTrue(ctx["current_timestamp_utc"])
        self.assertEqual(ctx["past_search_queries"], ["LFP battery cycle life"])
        self.assertEqual(len(ctx["related_messages"]), 2)

        prompt_block = memory.format_for_prompt(ctx)
        self.assertIn("Current UTC Timestamp:", prompt_block)
        self.assertIn("Past Battery Thread", prompt_block)
        self.assertIn("LFP cells trade peak energy density", prompt_block)


if __name__ == "__main__":
    unittest.main()
