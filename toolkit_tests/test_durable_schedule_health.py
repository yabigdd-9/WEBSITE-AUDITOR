"""Deterministic, network-free checks for the independent schedule monitor."""

import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from scripts import check_durable_schedule_health as health

REPO = "owner/repo"
TUESDAY = datetime(2026, 11, 17, 11, 0, tzinfo=timezone.utc)
DUE = datetime(2026, 11, 17, 4, 50, tzinfo=timezone.utc)


def checkpoint(expires_at="2026-12-17T13:55:00Z"):
    return {
        "name": "pipeline-state",
        "size_in_bytes": 1024,
        "expired": False,
        "expires_at": expires_at,
    }


def sample(run=None, *, jobs=None, artifacts=None):
    run = run or {
        "id": 77,
        "event": "schedule",
        "head_branch": "master",
        "status": "completed",
        "conclusion": "success",
        "created_at": "2026-11-17T05:15:00Z",
    }
    jobs = [{"name": "draft-pipeline", "conclusion": "success"}] if jobs is None else jobs
    artifacts = [checkpoint()] if artifacts is None else artifacts
    seen = []

    def fetch(path):
        seen.append(path)
        if "/workflows/" in path:
            return {"workflow_runs": [run]}
        if "/jobs" in path:
            return {"jobs": jobs}
        if "/artifacts" in path:
            return {"artifacts": artifacts}
        raise AssertionError("Unexpected endpoint " + path)

    return fetch, seen


class DurableScheduleHealthTests(unittest.TestCase):
    def test_workflow_run_fallback_is_read_only_and_schedule_scoped(self):
        workflow = (Path(__file__).resolve().parents[1]
                    / '.github/workflows/durable-worker-schedule-health.yml').read_text()
        self.assertIn("workflows: ['Cloud Canonical Website Audits']", workflow)
        self.assertIn('types: [completed]', workflow)
        self.assertIn('branches: [master]', workflow)
        self.assertIn("github.event.workflow_run.event == 'schedule'", workflow)
        self.assertIn("github.event.workflow_run.head_branch == 'master'", workflow)
        self.assertIn("github.event_name == 'workflow_run'", workflow)
        self.assertIn('  actions: read', workflow)
        self.assertNotIn('  actions: write', workflow)

    def test_due_slot_has_six_hour_grace(self):
        self.assertEqual(health.latest_expected_slot(TUESDAY), DUE)
        just_before_grace = datetime(2026, 11, 17, 10, 49, tzinfo=timezone.utc)
        last_friday = datetime(2026, 11, 13, 4, 50, tzinfo=timezone.utc)
        self.assertEqual(health.latest_expected_slot(just_before_grace), last_friday)
        self.assertEqual(health.latest_expected_slot(TUESDAY + timedelta(days=1)), DUE)

    def test_utc_required(self):
        with self.assertRaises(ValueError):
            health.latest_expected_slot(datetime(2026, 11, 17, 11, 0))
        with self.assertRaises(ValueError):
            health.verify_health(TUESDAY, lambda _: {}, "bad/path/extra")

    def test_success_requires_worker_and_artifact(self):
        fetch, calls = sample()
        result = health.verify_health(TUESDAY, fetch, REPO)
        self.assertEqual(result["due_utc"], DUE.isoformat())
        self.assertEqual(result["run_id"], 77)
        self.assertTrue(result["checkpoint_present"])
        self.assertEqual(result["checkpoint_expires_utc"], "2026-12-17T13:55:00+00:00")
        self.assertEqual(result["retention_required_until_utc"], "2026-11-20T10:50:00+00:00")
        self.assertEqual(len(calls), 3)
        self.assertIn("event=schedule", calls[0])

    def test_missing_scheduled_event_fails_even_if_other_audits_green(self):
        fetch, _ = sample(run={
            "id": 77, "event": "push", "head_branch": "master",
            "status": "completed", "conclusion": "success",
            "created_at": "2026-11-17T05:15:00Z",
        })
        with self.assertRaisesRegex(RuntimeError, "No scheduled"):
            health.verify_health(TUESDAY, fetch, REPO)

    def test_late_success_reports_verified_checkpoint_with_a_timing_warning(self):
        now = TUESDAY + timedelta(hours=12)
        fetch, _ = sample(run={
            "id": 77, "event": "schedule", "head_branch": "master",
            "status": "completed", "conclusion": "success",
            "created_at": "2026-11-17T13:57:45Z",
        })
        result = health.verify_health(now, fetch, REPO)
        self.assertTrue(result["checkpoint_present"])
        self.assertFalse(result["run_created_within_grace"])
        with patch.object(health, "verify_health", return_value=result), patch.dict(
            "os.environ", {"GITHUB_REPOSITORY": REPO}
        ), patch("builtins.print") as output:
            self.assertEqual(health.main(), 0)
        self.assertIn("::warning::", output.call_args.args[0])
        self.assertNotIn("healthy", output.call_args.args[0])

    def test_next_slot_run_does_not_get_credited_to_the_previous_slot(self):
        fetch, _ = sample(run={
            "id": 78, "event": "schedule", "head_branch": "master",
            "status": "completed", "conclusion": "success",
            "created_at": "2026-11-20T05:15:00Z",
        })
        with self.assertRaisesRegex(RuntimeError, "No scheduled"):
            health.verify_health(TUESDAY + timedelta(days=3, hours=-3), fetch, REPO)

    def test_stale_event_and_wrong_branch_fail(self):
        for date, branch in [
            ("2026-11-16T11:00:00Z", "master"),
            ("2026-11-17T05:15:00Z", "feature/test"),
        ]:
            with self.subTest(date=date, branch=branch):
                fetch, _ = sample(run={
                    "id": 77, "event": "schedule", "head_branch": branch,
                    "status": "completed", "conclusion": "success",
                    "created_at": date,
                })
                with self.assertRaisesRegex(RuntimeError, "No scheduled"):
                    health.verify_health(TUESDAY, fetch, REPO)

    def test_queued_failed_or_skipped_worker_fails(self):
        for status, conclusion, jobs in [
            ("in_progress", None, None),
            ("completed", "failure", None),
            ("completed", "success", [{"name": "draft-pipeline", "conclusion": "skipped"}]),
            ("completed", "success", []),
        ]:
            with self.subTest(status=status, conclusion=conclusion, jobs=jobs):
                run = {
                    "id": 77, "event": "schedule", "head_branch": "master",
                    "status": status, "conclusion": conclusion,
                    "created_at": "2026-11-17T05:15:00Z",
                }
                fetch, _ = sample(run=run, jobs=jobs)
                with self.assertRaises(RuntimeError):
                    health.verify_health(TUESDAY, fetch, REPO)

    def test_checkpoint_must_survive_next_slot_and_grace(self):
        for expires_at in ("2026-11-20T04:51:00Z", "2026-11-20T10:50:00Z"):
            with self.subTest(expires_at=expires_at):
                fetch, _ = sample(artifacts=[checkpoint(expires_at)])
                with self.assertRaisesRegex(RuntimeError, "expires before"):
                    health.verify_health(TUESDAY, fetch, REPO)
        fetch, _ = sample(artifacts=[checkpoint("2026-11-20T10:50:01Z")])
        self.assertTrue(health.verify_health(TUESDAY, fetch, REPO)["checkpoint_present"])

    def test_missing_or_invalid_expiry_is_unverified(self):
        for expires_at in (None, "invalid", "2026-12-17T13:55:00"):
            with self.subTest(expires_at=expires_at):
                fetch, _ = sample(artifacts=[checkpoint(expires_at)])
                with self.assertRaises(ValueError):
                    health.verify_health(TUESDAY, fetch, REPO)

    def test_friday_checkpoint_covers_the_weekend(self):
        friday = TUESDAY + timedelta(days=3)
        run = {
            "id": 78, "event": "schedule", "head_branch": "master",
            "status": "completed", "conclusion": "success",
            "created_at": "2026-11-20T05:15:00Z",
        }
        fetch, _ = sample(run, artifacts=[checkpoint("2026-11-23T10:50:01Z")])
        with self.assertRaisesRegex(RuntimeError, "expires before"):
            health.verify_health(friday, fetch, REPO)
        fetch, _ = sample(run, artifacts=[checkpoint("2026-11-24T10:50:01Z")])
        result = health.verify_health(friday, fetch, REPO)
        self.assertEqual(result["retention_required_until_utc"], "2026-11-24T10:50:00+00:00")

    def test_missing_empty_or_expired_checkpoint_fails(self):
        for artifacts in [
            [], [{"name": "pipeline-state", "size_in_bytes": 0, "expired": False}],
            [{"name": "pipeline-state", "size_in_bytes": 50, "expired": True}],
            [{"name": "public-review", "size_in_bytes": 50, "expired": False}],
        ]:
            with self.subTest(artifacts=artifacts):
                fetch, _ = sample(artifacts=artifacts)
                with self.assertRaisesRegex(RuntimeError, "checkpoint"):
                    health.verify_health(TUESDAY, fetch, REPO)

    def test_artifact_metadata_requires_boolean_expiry_and_integer_size(self):
        for field, value in (
            ("expired", None),
            ("expired", 0),
            ("size_in_bytes", True),
            ("size_in_bytes", "1024"),
            ("size_in_bytes", 1.5),
        ):
            with self.subTest(field=field, value=value):
                artifact = checkpoint()
                if value is None:
                    del artifact[field]
                else:
                    artifact[field] = value
                fetch, _ = sample(artifacts=[artifact])
                with self.assertRaisesRegex(RuntimeError, "checkpoint"):
                    health.verify_health(TUESDAY, fetch, REPO)


if __name__ == "__main__":
    unittest.main()
