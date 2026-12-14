"""Intelligent research planning and query decomposition for ATLAS."""

from __future__ import annotations

import re
from typing import Any

from backend.llm import GeminiClient, LLMAuthError, LLMInvalidResponseError, LLMRateLimitError, LLMNetworkError

_TRIVIAL_CONVERSATIONAL_PATTERNS = (
    r"^(hi|hello|hey|yo|good\s+(morning|afternoon|evening)|howdy)[!.,?\s]*$",
    r"^(thanks|thank\s+you|thx|cheers|ok|okay|got\s+it|cool|nice)[!.,?\s]*$",
    r"^(who\s+are\s+you|what\s+are\s+you|what\s+can\s+you\s+do|help)[?!.\s]*$",
)

_PLANNER_SYSTEM = """You are the Research Planner for ATLAS (Adaptive Web Intelligence Agent).
Your job is to analyze the user's question alongside conversation memory and decide:
1. Whether live web search is actually necessary.
2. How to break complex or multi-part questions into focused research sub-tasks.
3. What specific, high-signal web search queries to run first.

Rules:
- Set requires_search = false ONLY for:
  * Simple greetings, thanks, or small talk.
  * Questions about ATLAS itself ("who are you?", "how do you work?").
  * Follow-ups asking purely to reformat, summarize, or clarify information already present in the recent conversation history without needing new facts.
- Set requires_search = true for:
  * Factual questions, current events, statistics, comparisons, technical claims, historical verification, product/research evaluations, or follow-ups requesting new facts or updates.
- Never repeat queries already listed in previously executed search queries unless an explicit time update is needed.
- Keep search queries concise, specific, and optimized for web search engines (no boolean bloat).
- Return ONLY a valid JSON object matching this schema:
{
  "requires_search": boolean,
  "question_type": "conversational" | "factual" | "multi_faceted_research" | "temporal_comparison" | "follow_up",
  "reasoning": "1-2 sentences explaining why search is or is not required and the research angle.",
  "sub_tasks": [
    {"id": "task_1", "goal": "Specific question or dimension to investigate"}
  ],
  "search_queries": ["query 1", "query 2"]
}"""


def is_trivial_greeting(text: str) -> bool:
    """Fast local check to avoid wasting API calls on simple greetings."""
    cleaned = (text or "").strip().lower()
    if not cleaned:
        return True
    return any(re.match(pattern, cleaned) for pattern in _TRIVIAL_CONVERSATIONAL_PATTERNS)


class ResearchPlanner:
    """Decomposes user questions into research plans and targeted web queries."""

    def __init__(self, llm: GeminiClient, max_queries_per_round: int = 4) -> None:
        self.llm = llm
        self.max_queries_per_round = max(1, max_queries_per_round)

    def create_plan(
        self,
        user_query: str,
        memory_prompt: str,
        past_queries: list[str] | None = None,
    ) -> dict[str, Any]:
        """Analyze the question and produce an executable research plan."""
        clean_query = (user_query or "").strip()

        if is_trivial_greeting(clean_query):
            return {
                "requires_search": False,
                "question_type": "conversational",
                "reasoning": "Simple greeting or conversational prompt; no web search needed.",
                "sub_tasks": [],
                "search_queries": [],
            }

        past_list = past_queries or []
        past_block = (
            "Previously Executed Searches in This Thread:\n"
            + "\n".join(f"- {q}" for q in past_list[:15])
            if past_list
            else "Previously Executed Searches in This Thread: None"
        )

        prompt = (
            f"{memory_prompt}\n\n"
            f"{past_block}\n\n"
            f"Current User Question:\n{clean_query}\n\n"
            f"Generate at most {self.max_queries_per_round} initial search queries if requires_search is true."
        )

        try:
            plan = self.llm.generate_json(
                prompt=prompt,
                system_instruction=_PLANNER_SYSTEM,
                temperature=0.1,
                max_output_tokens=1024,
            )
            return self._normalize_plan(plan, clean_query)
        except (LLMAuthError, LLMRateLimitError, LLMNetworkError):
            # Surface critical API/connectivity errors to the orchestrator.
            raise
        except LLMInvalidResponseError:
            # Graceful deterministic fallback if model returns malformed JSON.
            return self._fallback_plan(clean_query)

    def _normalize_plan(self, raw: dict[str, Any], fallback_query: str) -> dict[str, Any]:
        requires_search = bool(raw.get("requires_search", True))
        question_type = str(raw.get("question_type") or "factual")
        if question_type not in {
            "conversational",
            "factual",
            "multi_faceted_research",
            "temporal_comparison",
            "follow_up",
        }:
            question_type = "factual" if requires_search else "conversational"

        reasoning = str(raw.get("reasoning") or "").strip() or (
            "Web search required to verify facts and gather multi-source evidence."
            if requires_search
            else "Answerable from existing conversation context without external search."
        )

        raw_tasks = raw.get("sub_tasks") or []
        sub_tasks: list[dict[str, str]] = []
        for idx, item in enumerate(raw_tasks[:5], start=1):
            if isinstance(item, dict) and item.get("goal"):
                sub_tasks.append(
                    {
                        "id": str(item.get("id") or f"task_{idx}"),
                        "goal": str(item["goal"]).strip(),
                    }
                )
            elif isinstance(item, str) and item.strip():
                sub_tasks.append({"id": f"task_{idx}", "goal": item.strip()})

        raw_queries = raw.get("search_queries") or []
        queries: list[str] = []
        for q in raw_queries:
            q_str = str(q).strip()
            if q_str and q_str not in queries:
                queries.append(q_str)
            if len(queries) >= self.max_queries_per_round:
                break

        if requires_search and not queries:
            queries = [fallback_query[:180]]
        if not requires_search:
            queries = []

        if requires_search and not sub_tasks:
            sub_tasks = [{"id": "task_1", "goal": fallback_query[:220]}]

        return {
            "requires_search": requires_search,
            "question_type": question_type,
            "reasoning": reasoning,
            "sub_tasks": sub_tasks,
            "search_queries": queries,
        }

    @staticmethod
    def _fallback_plan(user_query: str) -> dict[str, Any]:
        return {
            "requires_search": True,
            "question_type": "factual",
            "reasoning": "Planner used fallback decomposition to investigate the question via web search.",
            "sub_tasks": [{"id": "task_1", "goal": user_query[:220]}],
            "search_queries": [user_query[:180]],
        }
