"""Offline contract tests for local measurement writes."""
import sqlite3
import unittest

import mm_communion_layer as metrics
from mm_core import SCHEMA


class LearningTransactions(unittest.TestCase):
    def test_caller_controls_all_five_writes(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript(SCHEMA)
        db.executescript(SCHEMA)
        calls = (
            (metrics.measure_business_relational_depth, ("sample", {})),
            (metrics.calculate_gratitude_resonance, ("sample", {}, {})),
            (metrics.assess_offering_vs_transaction_mindset, ("sample", {}, {})),
            (metrics.track_business_interdependence, ("sample", {})),
            (metrics.monitor_macro_ecosystem_awareness, ({}, {})),
        )
        db.execute("BEGIN")
        for function, args in calls:
            with self.subTest(function=function.__name__):
                result = function(db, *args)
                self.assertNotEqual(result["status"], "error", result)
                self.assertTrue(db.in_transaction)
        self.assertEqual(db.execute("SELECT count(DISTINCT pattern) FROM mm_learning").fetchone()[0], 5)
        db.rollback()
        self.assertEqual(db.execute("SELECT count(*) FROM mm_learning").fetchone()[0], 0)

    def test_reapplying_schema_preserves_committed_data(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript(SCHEMA)
        with db:
            metrics.measure_business_relational_depth(db, "sample", {})
        db.executescript(SCHEMA)
        self.assertEqual(db.execute("SELECT pattern FROM mm_learning").fetchall(),
                         [("relational_depth_sample",)])

    def test_read_only_connection_cannot_fall_back_to_another_database(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript(SCHEMA)
        db.execute("PRAGMA query_only=ON")
        result = metrics.measure_business_relational_depth(db, "sample", {})
        self.assertEqual(result["status"], "error")
        self.assertEqual(db.execute("SELECT count(*) FROM mm_learning").fetchone()[0], 0)
