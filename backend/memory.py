"""Conversational and cross-session memory retrieval for ATLAS."""

from __future__ import annotations

import re
from typing import Any

from backend.database import Database, utc_now_iso

_STOP_WORDS = {
    "about", "above", "after", "again", "against", "almost", "alone", "along",
    "already", "also", "although", "always", "among", "another", "answer",
    "anyone", "anything", "around", "because", "before", "being", "below",
    "between", "both", "could", "current", "currently", "does", "doing",
    "during", "each", "either", "enough", "every", "explain", "first",
    "found", "from", "further", "have", "having", "here", "hers", "herself",
    "himself", "however", "into", "just", "know", "latest", "least", "like",
    "made", "make", "many", "more", "most", "much", "must", "myself", "need",
    "neither", "never", "only", "other", "ought", "ours", "ourselves", "over",
    "please", "quite", "rather", "really", "recent", "research", "same",
    "should", "since", "some", "someone", "something", "still", "such",
    "than", "that", "their", "theirs", "them", "themselves", "then", "there",
    "these", "they", "this", "those", "though", "through", "today", "under",
    "until", "very", "want", "were", "what", "when", "where", "whether",
    "which", "while", "whom", "whose", "will", "with", "within", "without",
    "would", "your", "yours", "yourself",
}


def extract_keywords(text: str, max_keywords: int = 6) -> list[str]:
    """Extract informative search keywords from a user query for memory lookup."""
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]{2,}", text or "")
    seen: set[str] = set()
    keywords: list[str] = []
    for token in tokens:
        lower = token.lower()
        if lower in _STOP_WORDS or lower in seen:
            continue
        seen.add(lower)
        keywords.append(lower)
        if len(keywords) >= max_keywords:
            break
    return keywords


class MemoryManager:
    """Retrieves thread history, prior research claims, and cross-conversation context."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def build_context(
        self,
        conversation_id: str,
        user_query: str,
        recent_limit: int = 10,
        related_limit: int = 4,
    ) -> dict[str, Any]:
        """Collect timestamped memory context for planning and synthesis."""
        recent_messages = self.db.get_messages(conversation_id, limit=recent_limit)
        prior_sessions = self.db.get_recent_research_sessions(conversation_id, limit=3)
        keywords = extract_keywords(user_query)

        related_messages: list[dict[str, Any]] = []
        if keywords:
            related_messages = self.db.search_messages_by_keywords(
                keywords=keywords,
                exclude_conversation_id=conversation_id,
                limit=related_limit,
            )

        past_searches = self.db.get_conversation_search_history(conversation_id, limit=20)

        return {
            "current_timestamp_utc": utc_now_iso(),
            "recent_messages": recent_messages,
            "prior_sessions": prior_sessions,
            "related_messages": related_messages,
            "past_search_queries": [s["query"] for s in past_searches],
            "keywords": keywords,
        }

    @staticmethod
    def format_for_prompt(context: dict[str, Any], max_chars: int = 4500) -> str:
        """Render memory context into a compact, date-aware prompt block."""
        sections: list[str] = [
            f"Current UTC Timestamp: {context.get('current_timestamp_utc', utc_now_iso())}"
        ]

        recent = context.get("recent_messages") or []
        if recent:
            lines = ["Recent Conversation History (chronological):"]
            for msg in recent[-8:]:
                role = "User" if msg["role"] == "user" else "ATLAS"
                snippet = msg["content"].strip().replace("\n", " ")
                if len(snippet) > 450:
                    snippet = snippet[:447] + "..."
                lines.append(f"- [{msg['created_at']}] {role}: {snippet}")
            sections.append("\n".join(lines))

        prior_sessions = context.get("prior_sessions") or []
        claims_lines: list[str] = []
        for sess in prior_sessions:
            for claim in (sess.get("claims") or [])[:4]:
                claims_lines.append(
                    f"- [{sess['created_at']}] ({claim['verification_status']}) {claim['claim_text']}"
                )
        if claims_lines:
            sections.append(
                "Previously Investigated Claims in This Conversation:\n"
                + "\n".join(claims_lines[:8])
            )

        related = context.get("related_messages") or []
        if related:
            lines = ["Relevant Snippets from Earlier Conversations:"]
            for msg in related[:4]:
                snippet = msg["content"].strip().replace("\n", " ")
                if len(snippet) > 300:
                    snippet = snippet[:297] + "..."
                lines.append(
                    f"- [{msg['created_at']}] ({msg.get('conversation_title', 'Past Chat')}) "
                    f"{msg['role']}: {snippet}"
                )
            sections.append("\n".join(lines))

        rendered = "\n\n".join(sections)
        if len(rendered) > max_chars:
            return rendered[: max_chars - 3] + "..."
        return rendered
