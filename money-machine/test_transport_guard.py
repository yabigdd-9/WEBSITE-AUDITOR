"""Verify review-only transport using disposable fixtures and no mail provider."""

import argparse
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import mm_transport
from commands import transport as transport_command


class TestTransportGuard(unittest.TestCase):
    def test_live_configuration_is_rejected(self):
        config = mm_transport.load_config()
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            mm_transport, "__file__", str(Path(tmp) / "mm_transport.py")
        ):
            config_file = Path(tmp) / "config" / "transport.json"
            config_file.parent.mkdir()
            for override in (
                {"provider": "himalaya"},
                {"provider": "mock"},
                {"enabled": True},
                {"external_send_allowed": True},
                {"daily_cap": 1},
                {"daily_cap": False},
            ):
                with self.subTest(override=override):
                    config_file.write_text(
                        json.dumps(config | override), encoding="utf-8"
                    )
                    with self.assertRaises(ValueError):
                        mm_transport.load_config()

    def test_split_operator_dispatch_cannot_execute(self):
        args = argparse.Namespace(cmd="transport-send", packet="1", execute=True)
        with self.assertRaisesRegex(ValueError, "review-only"):
            transport_command.handle(args)
        args.execute = False
        self.assertEqual(transport_command.handle(args)["status"], "DRY_RUN")

    def test_operator_dry_run_and_execute_without_runtime_state(self):
        operator = Path(__file__).resolve().with_name("mm_operator.py")
        cmd = [sys.executable, str(operator), "transport-send", "--packet", "1"]
        dry_run = subprocess.run(cmd, capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(dry_run.stdout)["status"], "DRY_RUN")
        blocked = subprocess.run(
            [*cmd, "--execute"], capture_output=True, text=True, check=False
        )
        self.assertEqual(blocked.returncode, 2)
        self.assertIn("review-only; live dispatch is blocked", blocked.stderr)
        self.assertEqual(blocked.stdout, "")

    def test_valid_review_packet_stays_review_only(self):
        result = mm_transport.preflight_packet(
            {
                "approval_status": "HUMAN_APPROVAL_REQUIRED",
                "send_enabled": False,
                "external_send_allowed": False,
                "outbound_sent": 0,
            }
        )
        self.assertTrue(result["passed"])
        self.assertFalse(result["external_send_allowed"])
        self.assertEqual(result["network_calls"], 0)


if __name__ == "__main__":
    unittest.main()
