"""Evidence Ledger management and strict anti-fabrication guardrails for ATLAS."""

from __future__ import annotations

import uuid
from typing import Any

from backend.database import utc_now_iso

VALID_STATUSES = (
    "Supported",
    "Conflicting",
    "Insufficient evidence",
    "Unverified",
)


class EvidenceLedger:
    """In-memory Evidence Ledger for a single research session.

    Ensures every claim's supporting and contradicting references map strictly
    to real URLs retrieved during web search, and enforces consistent
    verification statuses.
    """

    def __init__(self) -> None:
        self._claims: list[dict[str, Any]] = []
        self._sources_by_url: dict[str, dict[str, Any]] = {}

    def register_sources(self, sources: list[dict[str, Any]]) -> None:
        """Index verified Tavily source objects by exact URL."""
        for src in sources:
            url = str(src.get("url") or "").strip()
            if not url:
                continue
            existing = self._sources_by_url.get(url)
            if existing is None:
                self._sources_by_url[url] = dict(src)
            elif len(src.get("snippet", "")) > len(existing.get("snippet", "")):
                self._sources_by_url[url]["snippet"] = src["snippet"]

    @property
    def sources(self) -> list[dict[str, Any]]:
        return list(self._sources_by_url.values())

    @property
    def claims(self) -> list[dict[str, Any]]:
        return list(self._claims)

    def _resolve_sources(self, urls: list[Any]) -> list[dict[str, Any]]:
        """Keep only real sources that were actually collected in this session."""
        resolved: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw_url in urls or []:
            url = str(raw_url or "").strip()
            if not url or url in seen or url not in self._sources_by_url:
                continue
            seen.add(url)
            src = self._sources_by_url[url]
            resolved.append(
                {
                    "title": src.get("title", url),
                    "url": url,
                    "domain": src.get("domain", ""),
                    "snippet": src.get("snippet", ""),
                    "published_date": src.get("published_date"),
                    "accessed_at": src.get("accessed_at") or utc_now_iso(),
                }
            )
        return resolved

    @staticmethod
    def _enforce_status(
        proposed_status: str,
        supporting: list[dict[str, Any]],
        contradicting: list[dict[str, Any]],
    ) -> str:
        """Deterministically enforce verification status integrity."""
        if supporting and contradicting:
            return "Conflicting"
        if contradicting and not supporting:
            return "Conflicting" if proposed_status == "Conflicting" else "Unverified"
        if not supporting and not contradicting:
            if proposed_status in ("Insufficient evidence", "Unverified"):
                return proposed_status
            return "Insufficient evidence" if proposed_status == "Supported" else "Unverified"
        # supporting is non-empty and contradicting is empty
        if proposed_status in VALID_STATUSES and proposed_status != "Conflicting":
            return proposed_status
        return "Supported"

    def update_from_evaluation(self, raw_claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Validate and store evaluated claims against registered sources."""
        now = utc_now_iso()
        prior_by_text = {c["claim_text"].lower(): c for c in self._claims}
        updated: list[dict[str, Any]] = []

        for item in raw_claims or []:
            if not isinstance(item, dict):
                continue
            claim_text = str(item.get("claim_text") or "").strip()
            if not claim_text:
                continue

            supporting = self._resolve_sources(item.get("supporting_urls") or [])
            contradicting = self._resolve_sources(item.get("contradicting_urls") or [])

            proposed_status = str(item.get("verification_status") or "Unverified").strip()
            if proposed_status not in VALID_STATUSES:
                proposed_status = "Unverified"

            final_status = self._enforce_status(proposed_status, supporting, contradicting)

            source_urls: list[str] = []
            for src in supporting + contradicting:
                if src["url"] not in source_urls:
                    source_urls.append(src["url"])

            note = str(item.get("analysis_note") or "").strip()
            if not supporting and not contradicting and not note:
                note = "No retrieved source directly verified this claim."

            prev = prior_by_text.get(claim_text.lower())
            updated.append(
                {
                    "id": prev["id"] if prev else str(uuid.uuid4()),
                    "claim_text": claim_text,
                    "verification_status": final_status,
                    "supporting_sources": supporting,
                    "contradicting_sources": contradicting,
                    "source_urls": source_urls,
                    "analysis_note": note,
                    "created_at": prev["created_at"] if prev else now,
                    "updated_at": now,
                }
            )

        self._claims = updated
        return self.claims

    def has_conflicts(self) -> bool:
        return any(c["verification_status"] == "Conflicting" for c in self._claims)

    def has_gaps(self) -> bool:
        return any(
            c["verification_status"] in ("Insufficient evidence", "Unverified")
            for c in self._claims
        )

    def summary_stats(self) -> dict[str, int]:
        counts = {status: 0 for status in VALID_STATUSES}
        for claim in self._claims:
            counts[claim["verification_status"]] = counts.get(claim["verification_status"], 0) + 1
        counts["total"] = len(self._claims)
        return counts
