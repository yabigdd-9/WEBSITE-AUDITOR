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
