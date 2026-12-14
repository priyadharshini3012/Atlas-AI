"""Tavily Web Search integration and query deduplication for ATLAS."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

import requests

from backend.database import utc_now_iso


class SearchError(Exception):
    """Base error for web search failures."""


class SearchAuthError(SearchError):
    """Raised when the Tavily API key is missing or rejected."""


class SearchRateLimitError(SearchError):
    """Raised when the Tavily API rate limit or quota is exceeded."""


class SearchNetworkError(SearchError):
    """Raised on network, DNS, or timeout failures."""


def normalize_query(query: str) -> str:
    """Normalize a search query for duplicate detection."""
    cleaned = re.sub(r"[^\w\s-]", " ", (query or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def extract_domain(url: str) -> str:
    """Extract a clean hostname without leading www. from a URL."""
    try:
        parsed = urlparse(url)
        host = (parsed.netloc or "").lower()
        return host[4:] if host.startswith("www.") else host
    except ValueError:
        return ""


def is_valid_http_url(url: str) -> bool:
    """Return True if URL uses http or https and has a network location."""
    try:
        parsed = urlparse(url)
        return parsed.scheme in ("http", "https") and bool(parsed.netloc)
    except ValueError:
        return False


class TavilySearchClient:
    """Thin, reliable client for the Tavily Search REST API."""

    ENDPOINT = "https://api.tavily.com/search"

    def __init__(
        self,
        api_key: str,
        timeout: int = 25,
        max_results: int = 5,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.timeout = timeout
        self.max_results = max_results

    def search(
        self,
        query: str,
        max_results: int | None = None,
        search_depth: str = "basic",
    ) -> list[dict[str, Any]]:
        """Execute a Tavily search and return normalized source records."""
        clean_query = (query or "").strip()
        if not clean_query:
            return []

        if not self.api_key:
            raise SearchAuthError(
                "TAVILY_API_KEY is not configured. Add it to your backend .env file."
            )

        payload = {
            "api_key": self.api_key,
            "query": clean_query,
            "search_depth": search_depth,
            "max_results": max_results or self.max_results,
            "include_answer": False,
            "include_raw_content": False,
        }

        try:
            response = requests.post(
                self.ENDPOINT,
                json=payload,
                timeout=self.timeout,
            )
        except requests.Timeout as exc:
            raise SearchNetworkError(
                f"Web search timed out after {self.timeout}s for query: {clean_query}"
            ) from exc
        except requests.RequestException as exc:
            raise SearchNetworkError(
                f"Network error while contacting Tavily Search API: {exc}"
            ) from exc

        if response.status_code in (401, 403):
            raise SearchAuthError(
                "Tavily API key was rejected (unauthorized). Please verify TAVILY_API_KEY."
            )
        if response.status_code == 429:
            raise SearchRateLimitError(
                "Tavily API rate limit or credit quota reached. Please retry shortly."
            )
        if response.status_code >= 400:
            detail = response.text[:300]
            raise SearchError(
                f"Tavily Search API error ({response.status_code}): {detail}"
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise SearchError("Tavily Search API returned invalid JSON.") from exc

        raw_results = data.get("results") or []
        accessed_at = utc_now_iso()
        normalized: list[dict[str, Any]] = []

        for item in raw_results:
            url = str(item.get("url") or "").strip()
            if not is_valid_http_url(url):
                continue

            title = str(item.get("title") or "").strip() or extract_domain(url) or url
            snippet = str(item.get("content") or "").strip()
            if len(snippet) > 900:
                snippet = snippet[:897].rstrip() + "..."

            normalized.append(
                {
                    "title": title,
                    "url": url,
                    "domain": extract_domain(url),
                    "snippet": snippet,
                    "score": item.get("score"),
                    "published_date": item.get("published_date") or None,
                    "accessed_at": accessed_at,
                    "query": clean_query,
                }
            )

        return normalized


def deduplicate_sources(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge source entries by URL while preserving first-seen order and richer snippets."""
    by_url: dict[str, dict[str, Any]] = {}
    ordered_urls: list[str] = []

    for src in sources:
        url = src.get("url", "").strip()
        if not url:
            continue
        if url not in by_url:
            by_url[url] = dict(src)
            ordered_urls.append(url)
        else:
            existing = by_url[url]
            if len(src.get("snippet", "")) > len(existing.get("snippet", "")):
                existing["snippet"] = src["snippet"]
            if not existing.get("published_date") and src.get("published_date"):
                existing["published_date"] = src["published_date"]

    return [by_url[u] for u in ordered_urls]
