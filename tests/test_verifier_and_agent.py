"""Unit and workflow tests for conflict detection and the adaptive research loop."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from backend.agent import AtlasAgent
from backend.config import Config
from backend.database import Database


def _test_config(db_path: Path, max_iterations: int = 2) -> Config:
    return Config(
        gemini_api_key="test-gemini-key",
        tavily_api_key="test-tavily-key",
        gemini_model="gemini-3.5-flash-lite",
        database_path=db_path,
        max_search_iterations=max_iterations,
        max_queries_per_round=3,
        max_results_per_query=5,
        request_timeout=15,
        flask_port=5000,
        flask_debug=False,
    )


class TestVerifierAndAgentLoop(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_atlas.db"
        self.db = Database(self.db_path)
        self.conv = self.db.create_conversation("Battery Research")

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_conflict_triggers_followup_search_and_respects_budget(self) -> None:
        mock_llm = MagicMock()
        mock_search = MagicMock()

        # 1) Planner JSON -> 2) Verifier Round 1 (conflict + follow-up, plus a duplicate query to test dedup)
        # -> 3) Verifier Round 2 (still conflicting but resolved summary)
        mock_llm.generate_json.side_effect = [
            {
                "requires_search": True,
                "question_type": "multi_faceted_research",
                "reasoning": "Needs multi-source verification.",
                "sub_tasks": [{"id": "t1", "goal": "Verify solid-state EV launch year"}],
                "search_queries": ["solid state EV launch year"],
            },
            {
                "claims": [
                    {
                        "claim_text": "Company X will mass-produce solid-state EVs in 2026.",
                        "verification_status": "Conflicting",
                        "supporting_urls": ["https://news.example.com/2026-claim"],
                        "contradicting_urls": ["https://auto.example.org/2028-delay"],
                        "analysis_note": "Press release says 2026 while industry report cites 2028.",
                    }
                ],
                "sufficient_evidence": False,
                "unresolved_conflicts": ["2026 vs 2028 mass-production timeline"],
                "knowledge_gaps": ["Verify official 2026 investor filing"],
                "follow_up_queries": [
                    "solid state EV launch year",  # duplicate! should be filtered
                    "Company X solid state battery 2026 investor filing",
                ],
            },
            {
                "claims": [
                    {
                        "claim_text": "Company X targets limited pilot in 2026 and volume production in 2028.",
                        "verification_status": "Conflicting",
                        "supporting_urls": ["https://filing.example.com/pilot"],
                        "contradicting_urls": ["https://news.example.com/2026-claim"],
                        "analysis_note": "Filing clarifies pilot vs volume production, though media headlines conflict.",
                    }
                ],
                "sufficient_evidence": False,
                "unresolved_conflicts": ["Media headlines claim full launch in 2026 vs filing citing 2028 volume."],
                "knowledge_gaps": [],
                "follow_up_queries": ["should not run because max_iterations=2 reached"],
            },
        ]
        mock_llm.generate_text.return_value = (
            "Company X's investor filing indicates a 2026 pilot [3], while earlier media reports "
            "claimed full 2026 production [1] versus 2028 estimates [2]."
        )

        mock_search.search.side_effect = [
            [
                {
                    "title": "Media 2026 Claim",
                    "url": "https://news.example.com/2026-claim",
                    "domain": "news.example.com",
                    "snippet": "Company X aims for 2026 solid-state EVs.",
                    "published_date": "2026-01-10",
                    "accessed_at": "2026-12-14T00:00:00+00:00",
                },
                {
                    "title": "Auto Report 2028",
                    "url": "https://auto.example.org/2028-delay",
                    "domain": "auto.example.org",
                    "snippet": "Analysts project 2028 volume production.",
                    "published_date": "2026-03-01",
                    "accessed_at": "2026-12-14T00:00:00+00:00",
                },
            ],
            [
                {
                    "title": "Investor Filing",
                    "url": "https://filing.example.com/pilot",
                    "domain": "filing.example.com",
                    "snippet": "Pilot line starts 2026; mass volume slated for 2028.",
                    "published_date": "2026-05-01",
                    "accessed_at": "2026-12-14T00:00:00+00:00",
                }
            ],
        ]

        events = []
        agent = AtlasAgent(
            config=_test_config(self.db_path, max_iterations=2),
            db=self.db,
            llm=mock_llm,
            search_client=mock_search,
        )
        result = agent.run_turn(
            conversation_id=self.conv["id"],
            user_query="When will Company X launch solid-state EVs?",
            on_event=lambda t, p: events.append((t, p)),
        )

        # Search called exactly twice (1 in round 1, 1 deduplicated follow-up in round 2)
        self.assertEqual(mock_search.search.call_count, 2)
        executed_queries = [call.args[0] for call in mock_search.search.call_args_list]
        self.assertEqual(
            executed_queries,
            [
                "solid state EV launch year",
                "Company X solid state battery 2026 investor filing",
            ],
        )

        session = result["research_session"]
        self.assertEqual(session["iterations_used"], 2)
        self.assertEqual(session["search_count"], 2)
        self.assertEqual(len(session["sources"]), 3)
        self.assertEqual(session["evidence_ledger"][0]["verification_status"], "Conflicting")
        self.assertTrue(any(ev == "evidence_updated" for ev, _ in events))
        self.assertTrue(any(ev == "answer_ready" for ev, _ in events))

    def test_empty_search_results_handled_honestly(self) -> None:
        mock_llm = MagicMock()
        mock_search = MagicMock()

        mock_llm.generate_json.return_value = {
            "requires_search": True,
            "question_type": "factual",
            "reasoning": "Needs search.",
            "sub_tasks": [{"id": "t1", "goal": "Find obscure fact"}],
            "search_queries": ["obscure nonexistent benchmark 2026"],
        }
        mock_search.search.return_value = []

        agent = AtlasAgent(
            config=_test_config(self.db_path, max_iterations=2),
            db=self.db,
            llm=mock_llm,
            search_client=mock_search,
        )
        result = agent.run_turn(
            conversation_id=self.conv["id"],
            user_query="What is the obscure nonexistent benchmark?",
        )

        self.assertIn("could not find sufficient web evidence", result["assistant_message"]["content"].lower())
        self.assertEqual(result["research_session"]["status"], "partial")
        self.assertEqual(result["research_session"]["evidence_ledger"][0]["verification_status"], "Insufficient evidence")

    def test_conversational_greeting_skips_search(self) -> None:
        mock_llm = MagicMock()
        mock_search = MagicMock()
        mock_llm.generate_text.return_value = "Hello! Ask me any research question and I will investigate it with sources."

        agent = AtlasAgent(
            config=_test_config(self.db_path),
            db=self.db,
            llm=mock_llm,
            search_client=mock_search,
        )
        result = agent.run_turn(self.conv["id"], "Hello!")

        mock_search.search.assert_not_called()
        self.assertEqual(result["research_session"]["status"], "conversational")
        self.assertFalse(result["research_session"]["requires_search"])


if __name__ == "__main__":
    unittest.main()
