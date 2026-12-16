"""Upgrade checks using the shipped pre-migration schema and disposable data."""
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import mm_core as core


class LegacyUpgrade(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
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
