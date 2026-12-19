import unittest
from datetime import datetime, timezone

from scripts.hosted_intake import collect


class HostedIntakeTests(unittest.TestCase):
    def test_unique_review_only(self):
        def search(*args, **kwargs):
            return [{"public_website": "https://" + h} for h in (
                "www.sample.co.nz", "sample.co.nz", "example.org")]
        packet = collect(search, datetime.now(timezone.utc))
        self.assertEqual(len(packet["candidates"]), 1)
        self.assertIs(packet["candidates"][0]["audit_authorized"], False)

    def test_empty_search_fails(self):
        with self.assertRaises(RuntimeError):
            collect(lambda *a, **kw: [], datetime.now(timezone.utc))


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.state = dict(storage_authority="postgres", checkpoint_import=True, prospects={})
        self.packet = dict(candidates=[dict(domain="sample.co.nz", query="builder timaru",
                                             audit_authorized=False)])

    def test_repeat_and_expiry(self):
        from datetime import timedelta

        from scripts.intake_review_queue import shortlist
        self.assertEqual(shortlist(self.state, self.packet, self.now)["new"], 1)
        self.assertEqual(shortlist(self.state, self.packet, self.now)["repeated"], 1)
        self.assertEqual(shortlist(self.state, self.packet, self.now + timedelta(days=31))["new"], 1)
        self.assertFalse(self.state["prospects"])
        self.assertFalse(self.state["pending_search_review"]["sample.co.nz"]["audit_authorized"])

    def test_suppressed_and_existing(self):
        from scripts.intake_review_queue import shortlist
        self.state["prospects"]["id"] = dict(domain="www.sample.co.nz", status="suppressed")
        self.assertEqual(shortlist(self.state, self.packet, self.now)["already_known"], 1)
        self.assertFalse(self.state["pending_search_review"])
        self.assertEqual(self.state["prospects"]["id"]["status"], "suppressed")

    def test_reject_authorization(self):
        from scripts.intake_review_queue import shortlist
        self.packet["candidates"][0]["audit_authorized"] = True
        with self.assertRaises(ValueError):
            shortlist(self.state, self.packet, self.now)
        self.assertNotIn("pending_search_review", self.state)

    def test_storage_and_capacity(self):
        from unittest.mock import patch

        from scripts.intake_review_queue import shortlist
        with self.assertRaises(ValueError):
            shortlist({}, self.packet, self.now)
        with patch("scripts.intake_review_queue.CAPACITY", 0):
            self.assertEqual(shortlist(self.state, self.packet, self.now)["overflow"], 1)


class AustralianIntakeTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.state = dict(storage_authority="postgres", checkpoint_import=True, prospects={})

    def test_australian_candidates_only(self):
        def search(query, region, limit):
            self.assertEqual(region, "Australia")
            return [{"public_website": "https://" + h} for h in (
                "www.sample.com.au", "sample.com.au", "sample.co.nz", "example.org")]
        packet = collect(search, self.now, "australia")
        self.assertEqual(packet["market"], "australia")
        self.assertEqual([c["domain"] for c in packet["candidates"]], ["sample.com.au"])
        self.assertFalse(packet["candidates"][0]["audit_authorized"])

    def test_market_queues_are_isolated_and_deduplicated(self):
        from scripts.intake_review_queue import shortlist

        nz = dict(candidates=[dict(domain="sample.co.nz", query="builder timaru",
                                  audit_authorized=False)])
        au = dict(market="australia", candidates=[dict(domain="sample.com.au",
                     query="builder sydney", audit_authorized=False)])
        shortlist(self.state, nz, self.now)
        self.assertEqual(shortlist(self.state, au, self.now)["new"], 1)
        self.assertEqual(shortlist(self.state, au, self.now)["repeated"], 1)
        self.assertIn("sample.co.nz", self.state["pending_search_review"])
        self.assertIn("sample.com.au", self.state["pending_australia_search_review"])
        self.assertFalse(self.state["prospects"])

    def test_cross_market_and_authorized_candidates_rejected(self):
        from scripts.intake_review_queue import shortlist

        for domain, query, authorized in (
            ("sample.co.nz", "builder sydney", False),
            ("sample.com.au", "builder timaru", False),
            ("sample.com.au", "builder sydney", True),
        ):
            packet = dict(market="australia", candidates=[dict(
                domain=domain, query=query, audit_authorized=authorized)])
            with self.assertRaises(ValueError):
                shortlist(self.state, packet, self.now)
        self.assertNotIn("pending_australia_search_review", self.state)
