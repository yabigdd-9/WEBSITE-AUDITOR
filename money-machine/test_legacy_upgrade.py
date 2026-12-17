"""Upgrade checks using the shipped pre-migration schema and disposable data."""
from pathlib import Path
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import mm_core as core


class LegacyUpgrade(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.root = root
        (root / "database").mkdir()
        self.db = sqlite3.connect(root / "database/money_machine.db")
        self.addCleanup(self.db.close)
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript((Path(__file__).parent / "database/schema.sql").read_text())
        self.db.execute("INSERT INTO businesses(id,name,source,discovered_at,current_status) "
                        "VALUES(1,'Sample','fixture',?,'discovered')", (core.now(),))
        self.db.execute("INSERT INTO mm_holds(business_id,reason) VALUES(1,'legacy hold')")
        self.db.commit()
        self.backup = core.backup(root)

    def columns(self, table):
        return {row[1] for row in self.db.execute(f"PRAGMA table_info({table})")}

    def test_upgrade_preserves_hold_and_unknown_date(self):
        for _ in range(2):
            core.migrate(self.db, self.backup)
            self.assertIn("last_contact", self.columns("mm_deals"))
            self.assertIn("invalidated_reason", self.columns("mm_messages"))
            self.assertEqual(self.db.execute("SELECT business_id,reason,created_at FROM mm_holds").fetchall(),
                             [(1, "legacy hold", None)])
            with self.assertRaisesRegex(ValueError, "Suppressed"):
                core.eligible(self.db, 1)
            self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_failed_trigger_setup_rolls_back_column_changes(self):
        with patch.object(core, "TRIGGERS", "INVALID SQL;"):
            with self.assertRaises(sqlite3.OperationalError):
                core.migrate(self.db, self.backup)
        self.assertNotIn("created_at", self.columns("mm_holds"))
        self.assertNotIn("last_contact", self.columns("mm_deals"))
        self.assertNotIn("invalidated_reason", self.columns("mm_messages"))
        self.assertEqual(self.db.execute("SELECT reason FROM mm_holds").fetchone(), ("legacy hold",))

    def test_approval_check_on_legacy_database_is_read_only(self):
        path = self.root / "database/money_machine.db"
        before = path.read_bytes()
        result = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("mm_operator.py")), "approval-check", "1"],
            env=dict(os.environ, MM_ROOT=str(self.root), MM_PAID_ALLOWED="0",
                     MM_EXTERNAL_SEND_ALLOWED="0", MM_ALLOW_EXTERNAL_FREE_MODELS="0"),
            capture_output=True, text=True, timeout=30, check=True,
        )
        report = json.loads(result.stdout)
        self.assertEqual(report["business_id"], 1)
        self.assertFalse(report["all_passed"])
        self.assertTrue(any(not gate["passed"] for gate in report["gates"].values()))
        self.assertEqual(path.read_bytes(), before)


class OperatorUpgrade(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "database").mkdir()
        self.db = sqlite3.connect(self.root / "database/money_machine.db")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE mm_deals(id INTEGER PRIMARY KEY,business_id INTEGER NOT NULL,stage TEXT,updated_at TEXT);
            CREATE TABLE mm_proposals(id INTEGER PRIMARY KEY,business_id,recipient,price_nzd,style,deadline,created_at);
            CREATE TABLE mm_receipts(id INTEGER PRIMARY KEY,kind,business_id,object_id,source_system,external_id,
                                     artifact_path,artifact_hash,verified_by,verified_at,occurred_at,verification_note);
            INSERT INTO mm_deals VALUES(7,9,'SUPPRESSED','2026-01-01');
        """)

    def test_repeated_upgrade_preserves_deal_identity_and_suppression(self):
        backup = core.backup(self.root)
        for _ in range(2):
            core.migrate(self.db, backup)
            row = self.db.execute("SELECT id,business_id,stage,due,next_action FROM mm_deals").fetchone()
            self.assertEqual(row, (7, 9, "SUPPRESSED", None, None))
            self.db.execute("SELECT price_cents,send_receipt FROM mm_proposals")
            self.db.execute("SELECT amount_cents,content_hash FROM mm_receipts")

    def test_ambiguous_data_rolls_back_before_replacing_tables(self):
        for sql in ("INSERT INTO mm_proposals(id) VALUES(1)",
                    "INSERT INTO mm_receipts(id) VALUES(1)",
                    "INSERT INTO mm_deals VALUES(8,9,'DISCOVERED',NULL)"):
            with self.subTest(sql=sql):
                self.db.execute(sql)
                self.db.commit()
                before = list(self.db.iterdump())
                with self.assertRaises(sqlite3.IntegrityError):
                    core.migrate(self.db, core.backup(self.root))
                self.assertEqual(list(self.db.iterdump()), before)
                self.db.executescript("DELETE FROM mm_proposals; DELETE FROM mm_receipts; DELETE FROM mm_deals WHERE id=8;")

    def test_referenced_table_is_not_redirected(self):
        self.db.execute("CREATE TABLE history(receipt INTEGER REFERENCES mm_receipts(id))")
        with self.assertRaisesRegex(ValueError, "Referenced legacy"):
            core.migrate(self.db, core.backup(self.root))

    def test_manifest_without_database_cannot_authorize_upgrade(self):
        backup = core.backup(self.root)
        (backup / "manifest.json").write_text('{"items":[]}')
        with self.assertRaisesRegex(ValueError, "verified database snapshot"):
            core.migrate(self.db, backup)
