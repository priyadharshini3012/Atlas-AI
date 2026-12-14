"""Unit tests for the Evidence Ledger and anti-fabrication guardrails."""

import unittest

from backend.evidence import EvidenceLedger


class TestEvidenceLedger(unittest.TestCase):
    def setUp(self) -> None:
        self.ledger = EvidenceLedger()
        self.ledger.register_sources(
            [
                {
                    "title": "Source One",
                    "url": "https://example.org/one",
                    "domain": "example.org",
                    "snippet": "Study A reports 400 Wh/kg energy density.",
                    "published_date": "2026-02-01",
                    "accessed_at": "2026-12-14T00:00:00+00:00",
                },
                {
                    "title": "Source Two",
                    "url": "https://example.net/two",
                    "domain": "example.net",
                    "snippet": "Report B measures prototype cells at 320 Wh/kg.",
                    "published_date": "2026-03-10",
                    "accessed_at": "2026-12-14T00:00:00+00:00",
                },
            ]
        )

    def test_fabricated_urls_are_stripped_and_status_downgraded(self) -> None:
        claims = self.ledger.update_from_evaluation(
            [
                {
                    "claim_text": "Solid-state cells reach 900 Wh/kg today.",
                    "verification_status": "Supported",
                    "supporting_urls": ["https://fabricated.example.com/fake"],
                    "contradicting_urls": [],
                    "analysis_note": "Claimed by model",
                }
            ]
        )
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0]["supporting_sources"], [])
        self.assertEqual(claims[0]["source_urls"], [])
        # Cannot remain "Supported" without a real verified source!
        self.assertEqual(claims[0]["verification_status"], "Insufficient evidence")

    def test_conflicting_sources_force_conflicting_status(self) -> None:
        claims = self.ledger.update_from_evaluation(
            [
                {
                    "claim_text": "Prototype solid-state cells achieve 400 Wh/kg.",
                    "verification_status": "Supported",
                    "supporting_urls": ["https://example.org/one"],
                    "contradicting_urls": ["https://example.net/two"],
                    "analysis_note": "Source One cites 400 Wh/kg while Source Two cites 320 Wh/kg.",
                }
            ]
        )
        self.assertEqual(claims[0]["verification_status"], "Conflicting")
        self.assertTrue(self.ledger.has_conflicts())
        self.assertEqual(len(claims[0]["supporting_sources"]), 1)
        self.assertEqual(len(claims[0]["contradicting_sources"]), 1)


if __name__ == "__main__":
    unittest.main()
