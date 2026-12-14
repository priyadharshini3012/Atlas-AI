"""Adaptive Research Engine orchestrator for ATLAS.

Implements the controlled research loop:
Understand -> Plan -> Search -> Collect Evidence -> Evaluate -> Search Again if Necessary -> Generate Answer
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from backend.config import Config
from backend.database import Database, DatabaseError, utc_now_iso
from backend.evidence import EvidenceLedger
from backend.llm import (
    GeminiClient,
    LLMAuthError,
    LLMError,
    LLMInvalidResponseError,
    LLMNetworkError,
    LLMRateLimitError,
)
from backend.memory import MemoryManager
from backend.planner import ResearchPlanner
from backend.search import (
    SearchAuthError,
    SearchError,
    SearchNetworkError,
    SearchRateLimitError,
    TavilySearchClient,
    normalize_query,
)
from backend.verifier import EvidenceVerifier

logger = logging.getLogger(__name__)

EventCallback = Callable[[str, dict[str, Any]], None]

_CONVERSATIONAL_SYSTEM = """You are ATLAS (Adaptive Web Intelligence Agent), a rigorous AI research assistant.
The planner determined this prompt does not require live web search.
Respond helpfully, concisely, and accurately using the conversation history and current UTC timestamp.
Do NOT fabricate web URLs, external citations, or live statistics you did not search for."""

_SYNTHESIS_SYSTEM = """You are ATLAS (Adaptive Web Intelligence Agent).
Synthesize an evidence-grounded, well-structured answer based STRICTLY on the collected sources and Evidence Ledger.

Mandatory Rules:
1. Use inline numeric citations like [1], [2] corresponding ONLY to the numbered Collected Sources list.
2. NEVER invent URLs, sources, numbers, or dates not present in the Collected Sources or Conversation Memory.
3. Explicitly distinguish verified findings ("Supported") from uncertain ("Insufficient evidence" / "Unverified") and disputed ("Conflicting") information.
4. When sources conflict, present both perspectives neutrally with their respective citations (e.g., [1] vs [3]) and clearly explain the unresolved disagreement.
5. If evidence is insufficient to answer part of the question, state that transparently instead of guessing.
6. Use clean Markdown headings and bullet points where helpful, and end with a concise **Confidence & Evidence Summary** noting any unresolved conflicts or gaps."""


def _auto_title(query: str) -> str:
    clean = " ".join((query or "").strip().split())
    if len(clean) <= 56:
        return clean or "New Research"
    return clean[:53].rstrip() + "..."


class AtlasAgent:
    """Coordinates planning, adaptive search, evidence ledger, and synthesis."""

    def __init__(
        self,
        config: Config,
        db: Database,
        llm: GeminiClient | None = None,
        search_client: TavilySearchClient | None = None,
    ) -> None:
        self.config = config
        self.db = db
        self.llm = llm or GeminiClient(
            api_key=config.gemini_api_key,
            model=config.gemini_model,
            timeout=config.request_timeout,
        )
        self.search_client = search_client or TavilySearchClient(
            api_key=config.tavily_api_key,
            timeout=config.request_timeout,
            max_results=config.max_results_per_query,
        )
        self.memory = MemoryManager(db)
        self.planner = ResearchPlanner(
            llm=self.llm,
            max_queries_per_round=config.max_queries_per_round,
        )
        self.verifier = EvidenceVerifier(
            llm=self.llm,
            max_follow_up_queries=min(3, config.max_queries_per_round),
        )

    def run_turn(
        self,
        conversation_id: str,
        user_query: str,
        on_event: EventCallback | None = None,
    ) -> dict[str, Any]:
        """Execute one complete user turn and persist all artifacts."""
        clean_query = (user_query or "").strip()
        if not clean_query:
            raise ValueError("Question cannot be empty.")

        conv = self.db.get_conversation(conversation_id)
        if conv is None:
            raise LookupError(f"Conversation '{conversation_id}' not found.")

        if conv["title"] == "New Research" and not conv.get("messages"):
            self.db.update_conversation_title(conversation_id, _auto_title(clean_query))

        user_msg = self.db.add_message(conversation_id, "user", clean_query)
        session = self.db.create_research_session(
            conversation_id=conversation_id,
            query=clean_query,
            requires_search=True,
            status="running",
        )
        session_id = session["id"]
        timeline: list[dict[str, Any]] = []

        def emit(event_type: str, payload: dict[str, Any]) -> None:
            if event_type in ("status", "plan_ready", "search_completed", "evidence_updated", "error"):
                timeline.append(
                    {
                        "event": event_type,
                        "timestamp": utc_now_iso(),
                        **payload,
                    }
                )
            if on_event:
                on_event(event_type, payload)

        emit(
            "session_started",
            {"session_id": session_id, "conversation_id": conversation_id},
        )

        try:
            # 1. Understand & Memory Retrieval
            emit(
                "status",
                {
                    "phase": "memory",
                    "message": "Retrieving conversation context and timestamped memory...",
                    "iteration": 0,
                    "max_iterations": self.config.max_search_iterations,
                },
            )
            memory_ctx = self.memory.build_context(conversation_id, clean_query)
            memory_prompt = self.memory.format_for_prompt(memory_ctx)

            # 2. Intelligent Research Planning
            emit(
                "status",
                {
                    "phase": "planning",
                    "message": "Analyzing question and planning research strategy...",
                    "iteration": 0,
                    "max_iterations": self.config.max_search_iterations,
                },
            )
            plan = self.planner.create_plan(
                user_query=clean_query,
                memory_prompt=memory_prompt,
                past_queries=memory_ctx.get("past_search_queries"),
            )
            self.db.update_research_session(
                session_id,
                requires_search=plan["requires_search"],
                plan=plan,
            )
            emit(
                "plan_ready",
                {
                    "requires_search": plan["requires_search"],
                    "question_type": plan["question_type"],
                    "reasoning": plan["reasoning"],
                    "sub_tasks": plan["sub_tasks"],
                    "planned_queries": plan["search_queries"],
                },
            )

            # 3A. Conversational fast-path (no search needed)
            if not plan["requires_search"]:
                emit(
                    "status",
                    {
                        "phase": "synthesizing",
                        "message": "Generating conversational response from context...",
                        "iteration": 0,
                        "max_iterations": self.config.max_search_iterations,
                    },
                )
                answer_text = self._generate_conversational_answer(
                    clean_query, memory_prompt
                )
                updated_session = self.db.update_research_session(
                    session_id,
                    status="conversational",
                    iterations_used=0,
                    search_count=0,
                    sources=[],
                    timeline=timeline,
                    summary_notes="Answered directly without web search.",
                    completed_at=utc_now_iso(),
                )
                assistant_msg = self.db.add_message(
                    conversation_id=conversation_id,
                    role="assistant",
                    content=answer_text,
                    research_session_id=session_id,
                )
                result = {
                    "conversation_id": conversation_id,
                    "user_message": user_msg,
                    "assistant_message": assistant_msg,
                    "research_session": updated_session,
                }
                emit("answer_ready", result)
                return result

            # 3B. Adaptive Web Research Loop
            ledger = EvidenceLedger()
            executed_normalized: set[str] = set()
            pending_queries: list[str] = list(plan["search_queries"])
            iteration = 0
            total_searches = 0
            last_eval: dict[str, Any] = {
                "claims": [],
                "sufficient_evidence": False,
                "unresolved_conflicts": [],
                "knowledge_gaps": [],
                "follow_up_queries": [],
            }
            search_warnings: list[str] = []

            while pending_queries and iteration < self.config.max_search_iterations:
                # Filter duplicate queries before burning an iteration
                batch: list[str] = []
                for q in pending_queries:
                    norm = normalize_query(q)
                    if not norm or norm in executed_normalized:
                        continue
                    executed_normalized.add(norm)
                    batch.append(q)
                    if len(batch) >= self.config.max_queries_per_round:
                        break

                if not batch:
                    break

                iteration += 1
                emit(
                    "status",
                    {
                        "phase": "searching",
                        "message": f"Running web searches (round {iteration}/{self.config.max_search_iterations})...",
                        "iteration": iteration,
                        "max_iterations": self.config.max_search_iterations,
                    },
                )
                emit("search_started", {"iteration": iteration, "queries": batch})

                round_results: list[dict[str, Any]] = []
                round_errors: list[Exception] = []
                queries_executed: list[str] = []

                for q in batch:
                    try:
                        results = self.search_client.search(q)
                        total_searches += 1
                        queries_executed.append(q)
                        self.db.add_search_history(
                            research_session_id=session_id,
                            conversation_id=conversation_id,
                            iteration=iteration,
                            query=q,
                            normalized_query=normalize_query(q),
                            results=results,
                        )
                        round_results.extend(results)
                    except SearchAuthError:
                        raise
                    except (SearchRateLimitError, SearchNetworkError, SearchError) as exc:
                        round_errors.append(exc)
                        search_warnings.append(str(exc))
                        logger.warning("Search failed for '%s': %s", q, exc)

                if not queries_executed and round_errors and not ledger.sources:
                    # Every search failed and we have no evidence yet -> surface error cleanly.
                    raise round_errors[0]

                prev_source_count = len(ledger.sources)
                ledger.register_sources(round_results)
                new_sources_count = len(ledger.sources) - prev_source_count

                emit(
                    "search_completed",
                    {
                        "iteration": iteration,
                        "queries_executed": queries_executed,
                        "new_sources_count": new_sources_count,
                        "total_sources_count": len(ledger.sources),
                        "sources": ledger.sources,
                        "warnings": search_warnings[-2:] if round_errors else [],
                    },
                )

                # Collect & Evaluate Evidence
                emit(
                    "status",
                    {
                        "phase": "evaluating",
                        "message": f"Cross-checking sources and updating Evidence Ledger (round {iteration})...",
                        "iteration": iteration,
                        "max_iterations": self.config.max_search_iterations,
                    },
                )

                remaining = self.config.max_search_iterations - iteration
                last_eval = self.verifier.evaluate(
                    user_query=clean_query,
                    plan=plan,
                    ledger=ledger,
                    executed_normalized_queries=executed_normalized,
                    remaining_iterations=remaining,
                    current_timestamp_utc=memory_ctx["current_timestamp_utc"],
                )
                persisted_claims = self.db.replace_evidence_claims(
                    session_id, last_eval["claims"]
                )
                last_eval["claims"] = persisted_claims

                emit(
                    "evidence_updated",
                    {
                        "iteration": iteration,
                        "claims": persisted_claims,
                        "sufficient_evidence": last_eval["sufficient_evidence"],
                        "unresolved_conflicts": last_eval["unresolved_conflicts"],
                        "knowledge_gaps": last_eval["knowledge_gaps"],
                        "follow_up_queries": last_eval["follow_up_queries"],
                    },
                )

                if last_eval["sufficient_evidence"] or not last_eval["follow_up_queries"]:
                    break

                pending_queries = last_eval["follow_up_queries"]

            # 4. Synthesize Grounded Final Answer
            emit(
                "status",
                {
                    "phase": "synthesizing",
                    "message": "Synthesizing citation-backed answer from Evidence Ledger...",
                    "iteration": iteration,
                    "max_iterations": self.config.max_search_iterations,
                },
            )

            answer_text = self._synthesize_answer(
                user_query=clean_query,
                memory_prompt=memory_prompt,
                plan=plan,
                ledger=ledger,
                evaluation=last_eval,
                search_warnings=search_warnings,
            )

            session_status = "completed"
            if not ledger.sources or (
                not last_eval["sufficient_evidence"]
                and (last_eval["knowledge_gaps"] or last_eval["unresolved_conflicts"])
            ):
                session_status = "partial"

            summary_parts: list[str] = []
            stats = ledger.summary_stats()
            summary_parts.append(
                f"Claims: {stats['Supported']} supported, {stats['Conflicting']} conflicting, "
                f"{stats['Insufficient evidence']} insufficient, {stats['Unverified']} unverified."
            )
            if last_eval["unresolved_conflicts"]:
                summary_parts.append(
                    "Unresolved conflicts: " + "; ".join(last_eval["unresolved_conflicts"][:3])
                )
            if search_warnings:
                summary_parts.append("Search warnings: " + "; ".join(search_warnings[:2]))

            updated_session = self.db.update_research_session(
                session_id,
                status=session_status,
                iterations_used=iteration,
                search_count=total_searches,
                sources=ledger.sources,
                timeline=timeline,
                summary_notes=" | ".join(summary_parts),
                completed_at=utc_now_iso(),
            )
            assistant_msg = self.db.add_message(
                conversation_id=conversation_id,
                role="assistant",
                content=answer_text,
                research_session_id=session_id,
            )
            result = {
                "conversation_id": conversation_id,
                "user_message": user_msg,
                "assistant_message": assistant_msg,
                "research_session": updated_session,
            }
            emit("answer_ready", result)
            return result

        except (
            LLMAuthError,
            LLMRateLimitError,
            LLMNetworkError,
            LLMError,
            SearchAuthError,
            SearchRateLimitError,
            SearchNetworkError,
            SearchError,
            DatabaseError,
        ) as exc:
            logger.exception("Research session %s failed: %s", session_id, exc)
            error_msg = str(exc)
            try:
                self.db.update_research_session(
                    session_id,
                    status="failed",
                    timeline=timeline,
                    error_message=error_msg,
                    completed_at=utc_now_iso(),
                )
            except DatabaseError:
                pass
            emit(
                "error",
                {
                    "error_code": type(exc).__name__,
                    "message": error_msg,
                    "session_id": session_id,
                },
            )
            raise

    def _generate_conversational_answer(self, user_query: str, memory_prompt: str) -> str:
        prompt = (
            f"{memory_prompt}\n\n"
            f"User Message:\n{user_query}\n\n"
            "Provide a clear, helpful response."
        )
        return self.llm.generate_text(
            prompt=prompt,
            system_instruction=_CONVERSATIONAL_SYSTEM,
            temperature=0.3,
            max_output_tokens=1024,
        )

    def _synthesize_answer(
        self,
        user_query: str,
        memory_prompt: str,
        plan: dict[str, Any],
        ledger: EvidenceLedger,
        evaluation: dict[str, Any],
        search_warnings: list[str],
    ) -> str:
        sources = ledger.sources
        claims = ledger.claims

        if not sources:
            warning_note = (
                f"\n\nNote: Search encountered issues ({'; '.join(search_warnings[:2])})."
                if search_warnings
                else ""
            )
            return (
                "I could not find sufficient web evidence to verify an answer for this question. "
                "The web search returned no usable sources, so I cannot provide verified claims "
                f"without risking inaccuracy.{warning_note}\n\n"
                "**Suggestion:** Try rephrasing with more specific keywords, entities, or date ranges."
            )

        sources_block = "\n".join(
            f"[{idx}] {s.get('title', 'Untitled')} ({s.get('domain', '')})\n"
            f"    URL: {s['url']}\n"
            f"    Published: {s.get('published_date') or 'Unknown'} | Accessed: {s.get('accessed_at', '')}\n"
            f"    Snippet: {(s.get('snippet') or '').replace(chr(10), ' ')}"
            for idx, s in enumerate(sources, start=1)
        )

        url_to_index = {s["url"]: idx for idx, s in enumerate(sources, start=1)}
        claims_lines: list[str] = []
        for c in claims:
            sup_nums = [f"[{url_to_index[s['url']]}]" for s in c["supporting_sources"] if s["url"] in url_to_index]
            con_nums = [f"[{url_to_index[s['url']]}]" for s in c["contradicting_sources"] if s["url"] in url_to_index]
            claims_lines.append(
                f"- Status: {c['verification_status']} | Claim: {c['claim_text']}\n"
                f"  Supporting: {', '.join(sup_nums) or 'None'} | "
                f"Contradicting: {', '.join(con_nums) or 'None'}\n"
                f"  Note: {c.get('analysis_note', '')}"
            )

        conflicts_block = (
            "\n".join(f"- {c}" for c in evaluation.get("unresolved_conflicts") or [])
            or "None detected"
        )
        gaps_block = (
            "\n".join(f"- {g}" for g in evaluation.get("knowledge_gaps") or [])
            or "None"
        )

        prompt = (
            f"{memory_prompt}\n\n"
            f"User Question:\n{user_query}\n\n"
            f"Research Sub-Tasks:\n"
            + "\n".join(f"- {t['goal']}" for t in (plan.get("sub_tasks") or []))
            + "\n\nEvidence Ledger:\n"
            + ("\n".join(claims_lines) if claims_lines else "No structured claims extracted.")
            + f"\n\nUnresolved Conflicts:\n{conflicts_block}"
            + f"\n\nKnowledge Gaps:\n{gaps_block}"
            + f"\n\nCollected Sources (use [N] inline citations ONLY from this list):\n{sources_block}"
        )

        try:
            return self.llm.generate_text(
                prompt=prompt,
                system_instruction=_SYNTHESIS_SYSTEM,
                temperature=0.2,
                max_output_tokens=2400,
            )
        except (LLMAuthError, LLMRateLimitError, LLMNetworkError, LLMInvalidResponseError, LLMError) as exc:
            logger.warning("Synthesis fallback triggered: %s", exc)
            return self._deterministic_fallback_answer(user_query, ledger, evaluation, str(exc))

    @staticmethod
    def _deterministic_fallback_answer(
        user_query: str,
        ledger: EvidenceLedger,
        evaluation: dict[str, Any],
        error_reason: str,
    ) -> str:
        url_to_idx = {s["url"]: i for i, s in enumerate(ledger.sources, start=1)}
        lines = [
            f"### Research Summary for: {user_query}",
            "",
            f"> *Note: Narrative synthesis encountered an AI service error (`{error_reason}`), "
            "so ATLAS compiled the verified Evidence Ledger directly below.*",
            "",
        ]
        for claim in ledger.claims:
            cites = [
                f"[{url_to_idx[u]}]"
                for u in claim.get("source_urls", [])
                if u in url_to_idx
            ]
            cite_str = " " + " ".join(cites) if cites else ""
            lines.append(
                f"- **[{claim['verification_status']}]** {claim['claim_text']}{cite_str}"
            )
            if claim.get("analysis_note"):
                lines.append(f"  - *{claim['analysis_note']}*")
        if evaluation.get("unresolved_conflicts"):
            lines.append("")
            lines.append("**Unresolved Conflicts:**")
            for conflict in evaluation["unresolved_conflicts"]:
                lines.append(f"- {conflict}")
        return "\n".join(lines)
