"""Evidence verification, cross-source conflict detection, and sufficiency evaluation."""

from __future__ import annotations

from typing import Any

from backend.evidence import EvidenceLedger
from backend.llm import (
    GeminiClient,
    LLMAuthError,
    LLMInvalidResponseError,
    LLMNetworkError,
    LLMRateLimitError,
)
from backend.search import normalize_query

_VERIFIER_SYSTEM = """You are the Evidence Verifier and Conflict Detector for ATLAS.
Your responsibility is strict epistemic rigor:
1. Extract the key factual claims needed to answer the user's question and its sub-tasks.
2. Evaluate ONLY what the provided web sources actually state. Never extrapolate or invent support.
3. Map each claim to exact source URLs from the provided source list:
   - supporting_urls: URLs whose snippet explicitly supports the claim.
   - contradicting_urls: URLs whose snippet contradicts, disputes, or states conflicting numbers/dates/facts.
4. Assign verification_status accurately:
   - "Supported": At least one credible retrieved source directly supports the claim and none contradict it.
   - "Conflicting": Sources disagree on facts, figures, dates, or conclusions.
   - "Insufficient evidence": Sources only partially touch on the claim or lack key details.
   - "Unverified": No retrieved source substantiates the claim.
5. Decide whether evidence is sufficient or if additional targeted searches are needed to resolve conflicts or fill gaps.

Rules:
- ONLY use URLs that appear verbatim in the Provided Sources list.
- Do NOT repeat any query from Already Executed Queries.
- Return ONLY a valid JSON object matching this exact schema:
{
  "claims": [
    {
      "claim_text": "Clear factual statement",
      "verification_status": "Supported" | "Conflicting" | "Insufficient evidence" | "Unverified",
      "supporting_urls": ["https://..."],
      "contradicting_urls": ["https://..."],
      "analysis_note": "Brief explanation citing what sources agree or disagree on"
    }
  ],
  "sufficient_evidence": boolean,
  "unresolved_conflicts": ["Short description of any conflict across sources"],
  "knowledge_gaps": ["Short description of missing facts or unverified sub-tasks"],
  "follow_up_queries": ["targeted query to resolve conflict or gap"]
}"""


class EvidenceVerifier:
    """Evaluates collected sources into an Evidence Ledger and detects conflicts."""

    def __init__(self, llm: GeminiClient, max_follow_up_queries: int = 3) -> None:
        self.llm = llm
        self.max_follow_up_queries = max(1, max_follow_up_queries)

    def evaluate(
        self,
        user_query: str,
        plan: dict[str, Any],
        ledger: EvidenceLedger,
        executed_normalized_queries: set[str],
        remaining_iterations: int,
        current_timestamp_utc: str,
    ) -> dict[str, Any]:
        """Analyze collected sources, update the Evidence Ledger, and decide next step."""
        sources = ledger.sources
        if not sources:
            fallback_claims = [
                {
                    "claim_text": f"Information needed to answer: {user_query[:180]}",
                    "verification_status": "Insufficient evidence",
                    "supporting_urls": [],
                    "contradicting_urls": [],
                    "analysis_note": "Web search returned no usable sources.",
                }
            ]
            claims = ledger.update_from_evaluation(fallback_claims)
            return {
                "claims": claims,
                "sufficient_evidence": False,
                "unresolved_conflicts": [],
                "knowledge_gaps": ["No web search results were retrieved."],
                "follow_up_queries": [],
            }

        sources_block = self._format_sources(sources)
        sub_tasks = plan.get("sub_tasks") or []
        tasks_block = (
            "\n".join(f"- {t['goal']}" for t in sub_tasks)
            if sub_tasks
            else f"- {user_query}"
        )
        executed_block = (
            "\n".join(f"- {q}" for q in sorted(executed_normalized_queries))
            if executed_normalized_queries
            else "None"
        )

        prior_claims_block = ""
        if ledger.claims:
            prior_lines = [
                f"- [{c['verification_status']}] {c['claim_text']}"
                for c in ledger.claims[:10]
            ]
            prior_claims_block = "Previous Claim Drafts:\n" + "\n".join(prior_lines) + "\n\n"

        prompt = (
            f"Current UTC Timestamp: {current_timestamp_utc}\n"
            f"Remaining Search Iterations Allowed: {remaining_iterations}\n\n"
            f"User Question:\n{user_query}\n\n"
            f"Research Sub-Tasks:\n{tasks_block}\n\n"
            f"{prior_claims_block}"
            f"Already Executed Normalized Queries (do NOT repeat):\n{executed_block}\n\n"
            f"Provided Sources:\n{sources_block}\n\n"
            f"Evaluate the evidence, identify any conflicts, and suggest up to "
            f"{self.max_follow_up_queries} new follow-up queries ONLY if needed and "
            f"remaining_iterations > 0."
        )

        try:
            raw = self.llm.generate_json(
                prompt=prompt,
                system_instruction=_VERIFIER_SYSTEM,
                temperature=0.1,
                max_output_tokens=2048,
            )
        except (LLMAuthError, LLMRateLimitError, LLMNetworkError):
            raise
        except LLMInvalidResponseError:
            return self._fallback_evaluation(user_query, ledger, sources)

        claims = ledger.update_from_evaluation(raw.get("claims") or [])
        if not claims:
            return self._fallback_evaluation(user_query, ledger, sources)

        raw_followups = raw.get("follow_up_queries") or []
        filtered_followups: list[str] = []
        seen_norm = set(executed_normalized_queries)

        if remaining_iterations > 0:
            for q in raw_followups:
                q_str = str(q or "").strip()
                norm = normalize_query(q_str)
                if not q_str or not norm or norm in seen_norm:
                    continue
                seen_norm.add(norm)
                filtered_followups.append(q_str)
                if len(filtered_followups) >= self.max_follow_up_queries:
                    break

        unresolved_conflicts = [
            str(x).strip()
            for x in (raw.get("unresolved_conflicts") or [])
            if str(x).strip()
        ]
        # Ensure any claim marked Conflicting is reflected in unresolved_conflicts.
        for claim in claims:
            if claim["verification_status"] == "Conflicting":
                summary = f"{claim['claim_text']} ({claim['analysis_note']})"
                if not unresolved_conflicts:
                    unresolved_conflicts.append(summary)

        knowledge_gaps = [
            str(x).strip()
            for x in (raw.get("knowledge_gaps") or [])
            if str(x).strip()
        ]

        sufficient = bool(raw.get("sufficient_evidence", True))
        if (ledger.has_conflicts() or ledger.has_gaps()) and filtered_followups and remaining_iterations > 0:
            sufficient = False
        if not filtered_followups:
            # Cannot run another search round without novel queries; stop cleanly.
            sufficient = True if not (ledger.has_conflicts() or ledger.has_gaps()) else bool(raw.get("sufficient_evidence", False))

        return {
            "claims": claims,
            "sufficient_evidence": sufficient,
            "unresolved_conflicts": unresolved_conflicts,
            "knowledge_gaps": knowledge_gaps,
            "follow_up_queries": filtered_followups,
        }

    @staticmethod
    def _format_sources(sources: list[dict[str, Any]]) -> str:
        lines: list[str] = []
        for idx, src in enumerate(sources[:20], start=1):
            pub = src.get("published_date") or "Unknown date"
            snippet = (src.get("snippet") or "").replace("\n", " ").strip()
            if len(snippet) > 450:
                snippet = snippet[:447] + "..."
            lines.append(
                f"[{idx}] Title: {src.get('title', 'Untitled')}\n"
                f"    URL: {src.get('url')}\n"
                f"    Domain: {src.get('domain', '')} | Published: {pub} | Accessed: {src.get('accessed_at', '')}\n"
                f"    Snippet: {snippet}"
            )
        return "\n".join(lines)

    @staticmethod
    def _fallback_evaluation(
        user_query: str,
        ledger: EvidenceLedger,
        sources: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Deterministic fallback if verifier JSON parsing fails."""
        fallback_claims = [
            {
                "claim_text": f"Retrieved {len(sources)} web source(s) related to: {user_query[:160]}",
                "verification_status": "Insufficient evidence" if len(sources) < 2 else "Supported",
                "supporting_urls": [s["url"] for s in sources[:3]],
                "contradicting_urls": [],
                "analysis_note": "Structured verification fell back to source-level summary.",
            }
        ]
        claims = ledger.update_from_evaluation(fallback_claims)
        return {
            "claims": claims,
            "sufficient_evidence": True,
            "unresolved_conflicts": [],
            "knowledge_gaps": [],
            "follow_up_queries": [],
        }
