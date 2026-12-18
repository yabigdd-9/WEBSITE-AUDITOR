import unittest
from copy import deepcopy
from datetime import datetime, timezone

from scripts.agency_review import report
from scripts.intake_review_queue import shortlist


class Review(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 19, tzinfo=timezone.utc)
        self.domain = "fictional-plumbing.co.nz"
        self.f = dict(
            defect_key="missing_meta_description",
            evidence_ref="fixture:1",
            finding_id="meta",
            confidence="observed",
            source_url="https://" + self.domain + "/",
            independently_verified=True,
            evidence_check_status="ok",
        )
        self.p = dict(
            domain=self.domain,
            status="complete",
            audit=dict(domain=self.domain, status="complete", findings=[self.f]),
        )
        self.state = dict(
            storage_authority="postgres", checkpoint_import=True, prospects={"id": self.p}
        )

    def check(self):
        before = deepcopy(self.state)
        result = report(self.state, self.now)
        self.assertEqual(before, self.state)
        self.assertFalse(result["outbound_enabled"])
        return result

    def test_intake(self):
        row = dict(domain="sample.co.nz", query="builder timaru", audit_authorized=False)
        shortlist(self.state, dict(candidates=[row, row, dict(row, domain=self.domain)]), self.now)
        result = self.check()
        self.assertEqual(result, self.check())
        self.assertEqual(result["pending_policy"], 1)
        self.assertIn("PROPOSED CONCEPT", result["reviews"]["id"]["concept_html"])

    def test_block(self):
        for key, value in (
            ("independently_verified", 1),
            ("source_url", "https://other.co.nz"),
            ("evidence_ref", ""),
            ("confidence", "guess"),
        ):
            old = self.f[key]
            self.f[key] = value
            self.assertNotIn("concept_html", self.check()["reviews"]["id"])
            self.f[key] = old
        self.p["status"] = "suppressed"
        self.assertEqual(self.check()["decisions"], {"excluded": 1})

    def test_no_bootstrap(self):
        self.state.clear()
        with self.assertRaises(ValueError):
            report(self.state, self.now)

    def test_coverage(self):
        from datetime import timedelta

        from scripts.agency_coverage import coverage

        packets = [report(self.state, self.now - timedelta(minutes=30 * i)) for i in range(1, 49)]
        self.assertEqual(coverage(packets, self.now)["observed"], 48)
        packets[0] = packets[1]
        observed = coverage(packets, self.now)
        self.assertEqual(observed["duplicates"], 1)
        self.assertEqual(len(observed["missing_utc"]), 1)
