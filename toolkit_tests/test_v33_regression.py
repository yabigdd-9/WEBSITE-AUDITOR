"""v33 regression tests: discovery campaigns, pipeline dry-run, alert rules,
daily report attestation, fail-closed transport and approval gates.

Stdlib only. No network, no model calls, no real businesses, no sends.
"""
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../money-machine')))

import mm_core as c
import mm_discovery as disc
import mm_pipeline as p
import mm_approval as appr
import mm_reporting as rep
import mm_transport as transport


def fresh_db(tmp):
    path = Path(tmp) / 't.db'
    sqlite3.connect(path).close()
    d = c.connect(path)
    d.executescript("""
    CREATE TABLE IF NOT EXISTS businesses(id INTEGER PRIMARY KEY, name TEXT,
        public_website TEXT, region TEXT, source TEXT, discovered_at TEXT,
        current_status TEXT, is_dummy INTEGER DEFAULT 0, canonical_host TEXT,
        normalized_name TEXT);
    CREATE TABLE IF NOT EXISTS mm_evidence(id INTEGER PRIMARY KEY, business_id INTEGER);
    CREATE TABLE IF NOT EXISTS mm_contact_evidence(id INTEGER PRIMARY KEY,
        business_id INTEGER, recipient TEXT, permission_basis TEXT,
        permission_verified_by TEXT);
    CREATE TABLE IF NOT EXISTS mm_suppression(address TEXT PRIMARY KEY, reason TEXT, added_at TEXT);
    CREATE TABLE IF NOT EXISTS mm_messages(id INTEGER PRIMARY KEY, business_id INTEGER,
        recipient TEXT, body TEXT, invalidated_reason TEXT, approved_hash TEXT);
    CREATE TABLE IF NOT EXISTS email_verifications(id INTEGER PRIMARY KEY,
        prospect_id INTEGER, email TEXT, result_json TEXT);
    CREATE TABLE IF NOT EXISTS mm_events(id INTEGER PRIMARY KEY,
        event_at TEXT, action TEXT, business_id INTEGER, detail TEXT);
    CREATE TABLE IF NOT EXISTS mm_transport_config(business_id INTEGER PRIMARY KEY,
        transport TEXT NOT NULL, enabled_at TEXT NOT NULL,
        enabled_by TEXT NOT NULL, confirmed INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE IF NOT EXISTS mm_deals(id INTEGER PRIMARY KEY,
        business_id INTEGER, stage TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS campaign_businesses(id INTEGER PRIMARY KEY,
        campaign_id TEXT, business_id INTEGER, assigned_at TEXT);
    """)
    p.migrate(d)
    appr.migrate(d)
    return d


def add_business(d, name='Fixture Co', site='https://fixture.example.co.nz'):
    return d.execute("INSERT INTO businesses(name,public_website,discovered_at) "
                     "VALUES(?,?,?)", (name, site, c.now())).lastrowid


class DiscoveryIngest(unittest.TestCase):
    """Discovery ingest dedup and candidate normalization."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = fresh_db(self.tmp.name)

    def tearDown(self):
        self.d.close(); self.tmp.cleanup()

    def test_ingest_inserts_and_dedups(self):
        bid = add_business(self.d)
        p.enqueue(self.d, bid)
        cands = [
            {"name": "Plumb Co", "public_website": "https://plumb.co.nz",
             "region": "Canterbury", "source": "searxng-campaign:pilot"},
            {"name": "Plumb Co", "public_website": "https://plumb.co.nz",
             "region": "Canterbury", "source": "searxng-campaign:pilot"},  # dup host
        ]
        res = disc.ingest(self.d, cands, actor='test', dry_run=False)
        self.assertEqual(res["counts"]["inserted"], 1)
        self.assertEqual(res["counts"]["duplicates"], 1)
        self.assertEqual(res["outreach_eligible"], False)

    def test_ingest_dry_run_no_writes(self):
        cands = [{"name": "Spark Co", "public_website": "https://spark.co.nz",
                  "region": "Auckland", "source": "test"}]
        res = disc.ingest(self.d, cands, actor='test', dry_run=True)
        self.assertEqual(res["counts"]["inserted"], 1)
        # No business row should exist
        n = self.d.execute("SELECT count(*) FROM businesses").fetchone()[0]
        self.assertEqual(n, 0)

    def test_normalize_candidate_rejects_private_url(self):
        with self.assertRaises(ValueError):
            disc.normalize_candidate(
                {"name": "Internal", "public_website": "http://192.168.1.1/x"},
                "", "test")

    def test_searxng_candidates_search_blocked(self):
        with self.assertRaises(disc.SearchBlocked) as ctx:
            disc.searxng_candidates("plumber christchurch", "Canterbury",
                                    endpoint="http://127.0.0.1:9", limit=5)
        self.assertIn("BLOCKED_SEARCH", ctx.exception.code)


class PipelineDryRun(unittest.TestCase):
    """Pipeline loop dry-run mode (B9): advances nothing, no side effects."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = fresh_db(self.tmp.name)
        self.bid = add_business(self.d)
        p.enqueue(self.d, self.bid)

    def tearDown(self):
        self.d.close(); self.tmp.cleanup()

    def test_dry_run_advances_state_without_commit(self):
        import mm_workers as workers
        w = p.Worker('w-dry', workers.WORKERS['identity'][0],
                     workers.WORKERS['identity'][1], dry_run=True)
        n = w.run_once(self.d)
        self.assertEqual(n, 1)
        # State should NOT be committed (dry run rolls back)
        self.d.close()
        d2 = c.connect(Path(self.tmp.name) / 't.db')
        try:
            row = p.item(d2, self.bid)
            self.assertEqual(row['state'], 'DISCOVERED')
        finally:
            d2.close()

    def test_worker_runs_all_declared_stages(self):
        import mm_workers as workers
        for name, (states, handler) in workers.WORKERS.items():
            if name == 'audit':
                continue  # needs live HTTP
            bid = add_business(self.d, site=f'https://{name}.example.co.nz')
            p.enqueue(self.d, bid, state=states[0])
            w = p.Worker('w-' + name, states, handler, dry_run=True)
            w.run_once(self.d)
            row = p.item(self.d, bid)
            self.assertNotIn('Illegal transition', row['last_error'] or '',
                             f'{name} produced illegal target')


class AlertRules(unittest.TestCase):
    """Alert rule loading and evaluation (X5)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = fresh_db(self.tmp.name)
        self.rule_path = Path(self.tmp.name) / 'state' / 'alert-rules.yaml'
        self.rule_path.parent.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.d.close(); self.tmp.cleanup()

    def test_load_rules_defaults_when_missing(self):
        rules, source = rep.load_rules(Path(self.tmp.name) / 'nonexistent.yaml')
        self.assertEqual(source, 'defaults (no state/alert-rules.yaml present)')
        self.assertEqual(rules['dead_lettered_growth_per_hour_max'], 0)
        self.assertEqual(rules['discovery_campaign_failure_max_per_24h'], 0)
        self.assertEqual(rules['pipeline_stall_max_hours'], 2)
        self.assertEqual(rules['send_without_approval_max_per_24h'], 0)

    def test_load_rules_from_file(self):
        self.rule_path.write_text(
            "dead_lettered_growth_per_hour_max: 0\n"
            "pipeline_stall_max_hours: 2\n")
        rules, source = rep.load_rules(self.rule_path)
        self.assertEqual(source, 'state/alert-rules.yaml')
        self.assertEqual(rules['pipeline_stall_max_hours'], 2)

    def test_evaluate_alerts_returns_all_rules(self):
        rules, _ = rep.load_rules()
        result = rep.evaluate_alerts(rules)
        self.assertIn('alerts', result)
        self.assertIn('values', result)
        self.assertIn('rules_source', result)
        self.assertIn('evaluated_at', result)
        # Values should include the new rule keys (even if None/0)
        self.assertIn('discovery_campaign_failures_24h', result['values'])
        self.assertIn('sends_without_approval_24h', result['values'])


class DailyReportAttestation(unittest.TestCase):
    """Daily report safety attestation includes v33 fields (X3)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        # Create DB at the path mm_reporting._open_ro expects: root()/database/money_machine.db
        db_dir = Path(self.tmp.name) / 'database'
        db_dir.mkdir(parents=True, exist_ok=True)
        db_path = db_dir / 'money_machine.db'
        sqlite3.connect(str(db_path)).close()
        self.d = c.connect(str(db_path))
        # Initialize schema (same as fresh_db)
        self.d.executescript("""
        CREATE TABLE IF NOT EXISTS businesses(id INTEGER PRIMARY KEY, name TEXT,
            public_website TEXT, region TEXT, source TEXT, discovered_at TEXT,
            current_status TEXT, is_dummy INTEGER DEFAULT 0, canonical_host TEXT,
            normalized_name TEXT);
        CREATE TABLE IF NOT EXISTS mm_evidence(id INTEGER PRIMARY KEY, business_id INTEGER, checked_at TEXT);
        CREATE TABLE IF NOT EXISTS mm_messages(id INTEGER PRIMARY KEY, business_id INTEGER,
            recipient TEXT, body TEXT, created_at TEXT);
        CREATE TABLE IF NOT EXISTS mm_deals(id INTEGER PRIMARY KEY,
            business_id INTEGER, stage TEXT, updated_at TEXT);
        CREATE TABLE IF NOT EXISTS pipeline_items(
          business_id INTEGER PRIMARY KEY REFERENCES businesses(id),
          state TEXT NOT NULL, payload TEXT NOT NULL DEFAULT '{}',
          attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 5,
          next_retry_at TEXT, lease_owner TEXT, lease_until TEXT,
          heartbeat_at TEXT, last_error TEXT, error_fingerprint TEXT,
          repeat_count INTEGER DEFAULT 0, component TEXT, origin TEXT,
          classification TEXT, first_seen TEXT, last_seen TEXT,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS pipeline_events(
          id INTEGER PRIMARY KEY, business_id INTEGER NOT NULL,
          from_state TEXT, to_state TEXT NOT NULL, actor TEXT NOT NULL,
          reason TEXT NOT NULL, evidence TEXT, event_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS outreach_send_ledger(
          id INTEGER PRIMARY KEY, business_id INTEGER, recipient TEXT,
          content_hash TEXT, campaign TEXT, status TEXT, created_at TEXT,
          updated_at TEXT);
        """)
        p.migrate(self.d)
        self.bid = add_business(self.d)
        p.enqueue(self.d, self.bid)
        # Monkeypatch root to point at tmp for state file reads
        self._orig_root = c.root
        c.root = lambda: Path(self.tmp.name)

    def tearDown(self):
        c.root = self._orig_root
        self.d.close(); self.tmp.cleanup()

    def test_daily_report_has_v33_attestation_fields(self):
        result = rep.daily_report(write=False, quiet=True)
        att = result['safety_attestation']
        self.assertIn('discovery_campaigns_run:', att)
        self.assertIn('pipeline_items_advanced:', att)
        self.assertIn('sends_executed:', att)
        self.assertIn('model_calls: 0', att)
        self.assertIn('model_cost_usd: 0.0', att)
        self.assertIn('external_sends:', att)


class TransportFailClosed(unittest.TestCase):
    """Transport send path is fail-closed (C7, C8)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = fresh_db(self.tmp.name)
        self.bid = add_business(self.d)
        p.enqueue(self.d, self.bid, state='APPROVED')
        p.transition(self.d, self.bid, 'READY_TO_SEND', 'approval-engine', 'approved')

    def tearDown(self):
        self.d.close(); self.tmp.cleanup()

    def test_enable_send_requires_confirm(self):
        # Without confirm, enable_send should refuse before touching config
        try:
            transport.enable_send(self.d, self.bid, 'gmail', confirm=False)
            self.fail("enable_send without confirm should raise")
        except ValueError:
            pass

    def test_execute_send_blocked_without_transport_config(self):
        # No transport config enabled -> fail closed
        with self.assertRaises(ValueError):
            transport.execute_send(self.d, self.bid)
        # No ledger record should exist
        try:
            n = self.d.execute("SELECT count(*) FROM outreach_send_ledger").fetchone()[0]
        except sqlite3.OperationalError:
            n = 0
        self.assertEqual(n, 0)


class ApprovalGates(unittest.TestCase):
    """Approval gates block sends without evidence (C5, C6)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = fresh_db(self.tmp.name)
        self.bid = add_business(self.d)

    def tearDown(self):
        self.d.close(); self.tmp.cleanup()

    def _full_evidence(self):
        self.d.execute("INSERT INTO mm_evidence(business_id) VALUES(?)", (self.bid,))
        self.d.execute("INSERT INTO email_verifications(prospect_id,email,result_json) "
                       "VALUES(?,?,?)", (self.bid, 'office@fixture.example.co.nz',
                       json.dumps({'confidence_label': 'VERIFIED_HIGH'})))
        self.d.execute("INSERT INTO mm_contact_evidence(business_id,recipient,"
                       "permission_basis,permission_verified_by) VALUES(?,?,?,?)",
                       (self.bid, 'office@fixture.example.co.nz',
                        'INFERRED: published contact block', 'Dion'))
        self.d.execute("INSERT INTO mm_messages(business_id,recipient,body) VALUES(?,?,?)",
                       (self.bid, 'office@fixture.example.co.nz',
                        'Subject: fix\n\nFixture body.'))

    def test_missing_evidence_never_approves(self):
        # No pipeline item -> pipeline_state_valid fails -> NEEDS_REVIEW
        aid = appr.request_approval(self.d, self.bid)
        res = appr.decide(self.d, aid, 'test-actor', 'initial check')
        self.assertEqual(res['status'], 'NEEDS_REVIEW')
        self.assertFalse(all(g['passed'] for g in res['gates'].values()))

    def test_send_without_approval_blocked(self):
        self._full_evidence()
        with self.assertRaisesRegex(ValueError, 'NO_APPROVAL'):
            appr.plan_send(self.d, self.bid, 'office@fixture.example.co.nz',
                           'Subject: fix\n\nFixture body.', 'trial-campaign')

    def test_content_mismatch_blocked(self):
        self._full_evidence()
        p.enqueue(self.d, self.bid, state='OUTREACH_PENDING')
        aid = appr.request_approval(self.d, self.bid)
        appr.decide(self.d, aid, 'test-actor', 'all gates verified')
        with self.assertRaisesRegex(ValueError, 'CONTENT_MISMATCH'):
            appr.plan_send(self.d, self.bid, 'office@fixture.example.co.nz',
                           'Subject: CHANGED\n\ntampered.', 'trial-campaign')


if __name__ == '__main__':
    unittest.main()

class ReviewIsolation(unittest.TestCase):
    def test_unavailable_and_wrong_or_late_approval(self):
        d = sqlite3.connect(":memory:")
        self.assertIsNone(rep._count_sends_without_approval_24h(d))
        d.executescript("""
            CREATE TABLE outreach_send_ledger(status,sent_at,approval_id,business_id,content_hash);
            CREATE TABLE approval_records(id,business_id,status,content_hash,decided_at);
            INSERT INTO approval_records VALUES(1,2,'APPROVED','matched',datetime('now','-1 hour'));
            INSERT INTO outreach_send_ledger VALUES
                ('sent',datetime('now'),1,2,'matched'),
                ('sent',datetime('now'),1,2,'wrong'),
                ('sent',datetime('now','-2 hours'),1,2,'matched'),
                ('planned',null,null,2,'pending');
        """)
        self.assertEqual(rep._count_sends_without_approval_24h(d),2)
        d.close()

    def test_review_never_writes_provider_ledger(self):
        from unittest.mock import patch
        import mm_transport
        d = sqlite3.connect(":memory:")
        d.row_factory = sqlite3.Row
        d.executescript("""
            CREATE TABLE mm_transport_config(business_id,confirmed);
            INSERT INTO mm_transport_config VALUES(1,1);
            CREATE TABLE pipeline_items(business_id,state);
            INSERT INTO pipeline_items VALUES(1,'READY_TO_SEND');
        """)
        with patch('mm_approval.migrate'), patch('mm_approval.evaluate',return_value={'all_passed':True}):
            self.assertFalse(mm_transport.execute_send(d,1)['ledger_recorded'])
            self.assertEqual(d.execute('select count(*) from transport_reviews').fetchone()[0],1)
            self.assertIsNone(d.execute("select name from sqlite_master where name='outreach_send_ledger'").fetchone())
            d.execute('update mm_transport_config set confirmed=0')
            with self.assertRaises(ValueError):
                mm_transport.execute_send(d,1)
        d.close()

class QuoteFiles(unittest.TestCase):
    def test_quote_scope(self):
        from unittest.mock import patch
        from mm_operator import quote_file
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, MM_ROOT=tmp):
            with quote_file('estimate.json', output=True) as output:
                output.write('{}')
            with self.assertRaises(FileExistsError):
                quote_file('estimate.json', output=True)
            with self.assertRaises(ValueError):
                quote_file('../outside.txt')
            folder = Path(tmp) / 'quotes'
            (folder / 'body.txt').write_text('Scope')
            with quote_file('body.txt') as body:
                self.assertEqual(body.read(), 'Scope')
            (folder / 'link.txt').symlink_to(folder / 'body.txt')
            with self.assertRaises(OSError):
                quote_file('link.txt')

class LocalSearchCheck(unittest.TestCase):
    def test_only_fixed_local_service(self):
        from unittest.mock import patch
        from mm_operator import verify_local_search
        with patch('http.client.HTTPConnection') as connection:
            with self.assertRaises(ValueError):
                verify_local_search('https://example.org', 5)
            connection.assert_not_called()
            response = connection.return_value.getresponse.return_value.__enter__.return_value
            response.status = 302
            self.assertEqual(verify_local_search('http://127.0.0.1:8888', 5)['status'], 'ERROR')
            response.status = 200
            response.read.return_value = b'{"results":[]}'
            self.assertEqual(verify_local_search('http://127.0.0.1:8888', 5)['status'], 'OK')
