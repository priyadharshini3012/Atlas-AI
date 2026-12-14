"""Unit tests for Tavily web search integration and error handling."""

import unittest
from unittest.mock import MagicMock, patch

import requests

from backend.search import (
    SearchAuthError,
    SearchNetworkError,
    SearchRateLimitError,
    TavilySearchClient,
    deduplicate_sources,
    normalize_query,
)


class TestSearchIntegration(unittest.TestCase):
    def test_normalize_query_and_deduplicate_sources(self) -> None:
        self.assertEqual(
            normalize_query("  Solid-State   Batteries!! "),
            "solid-state batteries",
        )
        deduped = deduplicate_sources(
            [
                {"url": "https://example.com/a", "title": "A", "snippet": "short"},
                {"url": "https://example.com/a", "title": "A", "snippet": "much longer snippet"},
                {"url": "https://example.com/b", "title": "B", "snippet": "second"},
            ]
        )
        self.assertEqual(len(deduped), 2)
        self.assertEqual(deduped[0]["snippet"], "much longer snippet")

    def test_missing_api_key_raises_auth_error(self) -> None:
        client = TavilySearchClient(api_key="")
        with self.assertRaises(SearchAuthError):
            client.search("quantum computing")

    @patch("backend.search.requests.post")
    def test_search_extracts_and_filters_results(self, mock_post: MagicMock) -> None:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "results": [
                {
                    "title": "IEA Renewables Report",
                    "url": "https://www.iea.org/reports/renewables",
                    "content": "Solar PV led global capacity growth.",
                    "score": 0.95,
                    "published_date": "2026-01-15",
                },
                {
                    "title": "Bad URL entry",
                    "url": "javascript:alert(1)",
                    "content": "Should be ignored",
                },
            ]
        }
        mock_post.return_value = mock_resp

        client = TavilySearchClient(api_key="tvly-test")
        results = client.search("global solar capacity")

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["domain"], "iea.org")
        self.assertEqual(results[0]["published_date"], "2026-01-15")
        self.assertTrue(results[0]["accessed_at"])

    @patch("backend.search.requests.post")
    def test_rate_limit_and_timeout_errors(self, mock_post: MagicMock) -> None:
        rate_resp = MagicMock()
        rate_resp.status_code = 429
        mock_post.return_value = rate_resp

        client = TavilySearchClient(api_key="tvly-test")
        with self.assertRaises(SearchRateLimitError):
            client.search("rate limit test")

        mock_post.side_effect = requests.Timeout("timed out")
        with self.assertRaises(SearchNetworkError):
            client.search("timeout test")


if __name__ == "__main__":
    unittest.main()
