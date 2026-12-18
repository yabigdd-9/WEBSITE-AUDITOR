import unittest
from datetime import datetime, timedelta, timezone

from scripts.cloud_weekly_evidence import coverage


class WeeklyEvidence(unittest.TestCase):
    def test_only_single_scheduled_success_counts(self):
        end = datetime(2026, 12, 18, 4, 50, tzinfo=timezone.utc)
        runs = [dict(event="schedule", head_branch="master", conclusion="success",
                     created_at=(end - timedelta(hours=i * 6)).isoformat()) for i in range(1, 29)]
        self.assertEqual(coverage(end, runs, 4, 50, 6), (28, 28, end))
        runs[0]["event"] = "push"
        runs[1]["conclusion"] = "failure"
        runs[2]["head_branch"] = "test"
        runs.append(runs[3])
        runs.append(dict(runs[4], created_at=end.isoformat()))
        self.assertEqual(coverage(end, runs, 4, 50, 6), (24, 28, end))

    def test_prior_day_boundary(self):
        now = datetime(2026, 12, 18, 0, 0, tzinfo=timezone.utc)
        expected = datetime(2026, 12, 17, 1, 31, tzinfo=timezone.utc)
        self.assertEqual(coverage(now, [], 1, 31, 24), (0, 7, expected))
