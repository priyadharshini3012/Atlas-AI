"""Unit tests for intelligent research planning."""

import unittest
from unittest.mock import MagicMock

from backend.llm import LLMAuthError, LLMInvalidResponseError
from backend.planner import ResearchPlanner, is_trivial_greeting


class TestResearchPlanner(unittest.TestCase):
    def test_trivial_greetings_skip_llm_and_search(self) -> None:
        mock_llm = MagicMock()
        planner = ResearchPlanner(llm=mock_llm, max_queries_per_round=4)

        for greeting in ("hi", "Hello!", "thanks", "Who are you?"):
            self.assertTrue(is_trivial_greeting(greeting))
            plan = planner.create_plan(greeting, memory_prompt="Current UTC Timestamp: 2026-12-14")
            self.assertFalse(plan["requires_search"])
            self.assertEqual(plan["question_type"], "conversational")
            self.assertEqual(plan["search_queries"], [])

        mock_llm.generate_json.assert_not_called()

    def test_complex_question_decomposes_into_subtasks_and_bounded_queries(self) -> None:
        mock_llm = MagicMock()
        mock_llm.generate_json.return_value = {
            "requires_search": True,
            "question_type": "multi_faceted_research",
            "reasoning": "Requires comparing battery chemistry metrics and timelines.",
            "sub_tasks": [
                {"id": "t1", "goal": "Compare solid-state vs LFP energy density"},
                {"id": "t2", "goal": "Check commercialization timelines"},
            ],
            "search_queries": [
                "solid state vs LFP battery energy density Wh/kg",
                "solid state EV battery commercialization timeline 2026",
                "LFP battery fast charging speeds",
                "solid state battery manufacturing bottlenecks",
                "extra query beyond limit",
            ],
        }
        planner = ResearchPlanner(llm=mock_llm, max_queries_per_round=3)
        plan = planner.create_plan(
            "Compare solid-state and LFP EV batteries.",
            memory_prompt="Current UTC Timestamp: 2026-12-14",
        )

        self.assertTrue(plan["requires_search"])
        self.assertEqual(plan["question_type"], "multi_faceted_research")
        self.assertEqual(len(plan["sub_tasks"]), 2)
        self.assertEqual(len(plan["search_queries"]), 3)

    def test_invalid_json_falls_back_gracefully(self) -> None:
        mock_llm = MagicMock()
        mock_llm.generate_json.side_effect = LLMInvalidResponseError("bad json")
        planner = ResearchPlanner(llm=mock_llm)

        plan = planner.create_plan("What is the latest Python 3.13 GIL status?", "Memory")
        self.assertTrue(plan["requires_search"])
        self.assertEqual(len(plan["search_queries"]), 1)

    def test_auth_error_propagates(self) -> None:
        mock_llm = MagicMock()
        mock_llm.generate_json.side_effect = LLMAuthError("Invalid key")
        planner = ResearchPlanner(llm=mock_llm)

        with self.assertRaises(LLMAuthError):
            planner.create_plan("Compare fusion startups", "Memory")


if __name__ == "__main__":
    unittest.main()
