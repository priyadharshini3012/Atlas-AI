"""Integration tests for Flask API endpoints, SSE streaming, and error handling."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from backend.app import create_app
from backend.config import Config
from backend.llm import LLMAuthError, LLMRateLimitError
from backend.search import SearchNetworkError


def _make_config(db_path: Path) -> Config:
    return Config(
        gemini_api_key="test-gemini",
        tavily_api_key="test-tavily",
        gemini_model="gemini-3.5-flash-lite",
        database_path=db_path,
        max_search_iterations=2,
        max_queries_per_round=3,
        max_results_per_query=5,
        request_timeout=15,
        flask_port=5000,
        flask_debug=False,
    )


class TestFlaskAPI(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "api_test.db"
        self.mock_llm = MagicMock()
        self.mock_search = MagicMock()
        self.app = create_app(
            config=_make_config(self.db_path),
            llm_client=self.mock_llm,
            search_client=self.mock_search,
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_health_and_conversation_crud(self) -> None:
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        h_data = health.get_json()
        self.assertTrue(h_data["gemini_configured"])
        self.assertNotIn("gemini_api_key", h_data)

        created = self.client.post("/api/conversations", json={"title": "Test Topic"})
        self.assertEqual(created.status_code, 201)
        conv_id = created.get_json()["conversation"]["id"]

        listed = self.client.get("/api/conversations")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(len(listed.get_json()["conversations"]), 1)

        fetched = self.client.get(f"/api/conversations/{conv_id}")
        self.assertEqual(fetched.status_code, 200)

        deleted = self.client.delete(f"/api/conversations/{conv_id}")
        self.assertEqual(deleted.status_code, 200)

        missing = self.client.get(f"/api/conversations/{conv_id}")
        self.assertEqual(missing.status_code, 404)

    def test_chat_validation_and_end_to_end_json_and_sse(self) -> None:
        bad = self.client.post("/api/chat", json={"message": "   "})
        self.assertEqual(bad.status_code, 400)

        self.mock_llm.generate_json.side_effect = [
            {
                "requires_search": True,
                "question_type": "factual",
                "reasoning": "Needs verification.",
                "sub_tasks": [{"id": "t1", "goal": "Check Python 3.13 GIL status"}],
                "search_queries": ["Python 3.13 free-threaded GIL"],
            },
            {
                "claims": [
                    {
                        "claim_text": "Python 3.13 introduced experimental free-threaded mode.",
                        "verification_status": "Supported",
                        "supporting_urls": ["https://docs.python.org/3.13/whatsnew"],
                        "contradicting_urls": [],
                        "analysis_note": "Confirmed in Python 3.13 release notes.",
                    }
                ],
                "sufficient_evidence": True,
                "unresolved_conflicts": [],
                "knowledge_gaps": [],
                "follow_up_queries": [],
            },
        ]
        self.mock_llm.generate_text.return_value = "Python 3.13 adds experimental free-threaded mode [1]."
        self.mock_search.search.return_value = [
            {
                "title": "What's New In Python 3.13",
                "url": "https://docs.python.org/3.13/whatsnew",
                "domain": "docs.python.org",
                "snippet": "Python 3.13 introduces experimental support for running with the GIL disabled.",
                "published_date": "2024-10-07",
                "accessed_at": "2026-12-14T00:00:00+00:00",
            }
        ]

        res = self.client.post(
            "/api/chat",
            json={"message": "Does Python 3.13 support free-threaded mode?"},
        )
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        session_id = body["research_session"]["id"]

        research_res = self.client.get(f"/api/research/{session_id}")
        self.assertEqual(research_res.status_code, 200)
        session = research_res.get_json()["research_session"]
        self.assertEqual(session["evidence_ledger"][0]["verification_status"], "Supported")

        # Also test SSE streaming endpoint
        self.mock_llm.generate_text.return_value = "Hi there!"
        sse_res = self.client.post(
            "/api/chat",
            json={"message": "Hi", "stream": True, "conversation_id": body["conversation_id"]},
        )
        self.assertEqual(sse_res.status_code, 200)
        sse_text = sse_res.get_data(as_text=True)
        self.assertIn("event: connected", sse_text)
        self.assertIn("event: answer_ready", sse_text)

    def test_api_error_mapping(self) -> None:
        self.mock_llm.generate_json.side_effect = LLMAuthError("Bad Gemini key")
        res = self.client.post("/api/chat", json={"message": "Explain CRISPR trials"})
        self.assertEqual(res.status_code, 401)
        self.assertEqual(res.get_json()["code"], "API_AUTH_ERROR")

        self.mock_llm.generate_json.side_effect = LLMRateLimitError("Quota exceeded")
        res2 = self.client.post("/api/chat", json={"message": "Explain CRISPR trials"})
        self.assertEqual(res2.status_code, 429)
        self.assertEqual(res2.get_json()["code"], "RATE_LIMIT_ERROR")

        self.mock_llm.generate_json.side_effect = [
            {
                "requires_search": True,
                "question_type": "factual",
                "reasoning": "Search required.",
                "sub_tasks": [{"id": "t1", "goal": "Search"}],
                "search_queries": ["crispr clinical trials"],
            }
        ]
        self.mock_search.search.side_effect = SearchNetworkError("Tavily unreachable")
        res3 = self.client.post("/api/chat", json={"message": "Explain CRISPR trials"})
        self.assertEqual(res3.status_code, 503)
        self.assertEqual(res3.get_json()["code"], "NETWORK_ERROR")


if __name__ == "__main__":
    unittest.main()
