"""Deterministic MoneyMachine integrity layer. No network or model clients.

Local evidence attestation is not independent provider verification. A person with
write access to the DB can change its schema; these gates protect normal use.
"""
import datetime as dt
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import sqlite3
import tarfile
import time
import uuid
from urllib.parse import urlsplit

UTC = dt.timezone.utc
STAGES = ('DISCOVERED','VERIFIED','AUDITED','QUALIFIED','DRAFT_READY','AWAITING_APPROVAL','APPROVED_TO_SEND','SENT','REPLIED','CALL_OR_DISCOVERY','PROPOSAL_READY','PROPOSAL_SENT','WON','LOST','SUPPRESSED')
CLAIM_TYPES = (
    'observed_fact', 'explicit_request', 'interpretation', 'hypothesis',
    'contradiction',
)


class OperatorError(Exception):
    """Base exception for mm_operator."""
    pass


class ValidationError(OperatorError):
    """Raised for input/data validation failures."""
    pass


class OperationalError(OperatorError):
    """Raised for runtime/operational failures."""
    pass

def now(): return dt.datetime.now(UTC).isoformat()
def root(): return Path(os.environ.get('MM_ROOT', Path(__file__).resolve().parents[1])).resolve()


def validate_environment():
    """Fail-fast environment validation for runtime operations.

    Skipped for commands that do not touch the MoneyMachine database
    (e.g. ``supervisor stop``, ``init`` which creates the DB).
    """
    r = root()
    if not r.exists():
        raise OperationalError(f"MM_ROOT directory does not exist: {r}")
    if not (r / 'database').exists():
        raise OperationalError("Database directory missing")


def safe_path(path, base=None) -> Path:
    """Resolve *path* relative to *base*, rejecting any result that escapes *base*.

    Prevents path-traversal attacks (e.g. ``../../etc/passwd``) by ensuring the
    resolved path stays within the allowed base directory.

    Args:
        path:  Filesystem path to resolve (may be relative or absolute).
        base:  Containment root.  Defaults to :func:`root`.  When *path* is
               relative it is joined to *base*; when absolute it must already
               lie within *base*.

    Returns:
        Resolved, normalised :class:`~pathlib.Path`.

    Raises:
        ValueError: If the resolved path escapes *base*.
    """
    base = (Path(base) if base else root()).resolve()
    p = Path(path)
    # For both relative and absolute paths, resolve to absolute path first
    if p.is_absolute():
        target = p.resolve()
    else:
        target = (base / p).resolve()
    # Check that the resolved path is within the base directory
    try:
        target.relative_to(base)        # containment check
    except ValueError:
        raise ValueError(f"Path escapes base directory: {target}")
    return target
# Alias for callers that prefer an explicit name.
workspace_path = safe_path


def sha(data): return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()
def digest(recipient, body): return sha(recipient.strip().lower()+'\n'+body)
def proposal_digest(recipient, body, price): return sha(json.dumps([recipient.strip().lower(),body,price],separators=(',',':')))
def timestamp(value):
    # Legacy SQLite CURRENT_TIMESTAMP is UTC without an offset. Retain raw source.
    t = dt.datetime.fromisoformat(value.replace('Z','+00:00'))
    return t.replace(tzinfo=UTC) if t.tzinfo is None else t.astimezone(UTC)
def fresh(checked, days=7):
    try: return dt.timedelta(0) <= dt.datetime.now(UTC)-timestamp(checked) <= dt.timedelta(days=days)
    except (ValueError,TypeError,AttributeError): return False

def public_url(url):
    p=urlsplit(url); host=(p.hostname or '').lower().removeprefix('www.')
    if p.scheme not in ('https','http') or not host or p.username or p.password or p.port not in (None,80,443): raise ValueError('Public HTTP(S) website URL required')
    if host=='localhost' or host.endswith(('.local','.internal')): raise ValueError('Private website URL rejected')
    try:
        if not ipaddress.ip_address(host).is_global: raise ValueError('Private IP rejected')
    except ValueError as e:
        if 'Private IP' in str(e): raise
    return host

def connect(path=None, readonly=False):
    p=Path(path) if path else root()/'database/money_machine.db'
    d=sqlite3.connect('file:'+str(p)+('?mode=ro' if readonly else '?mode=rw'),uri=True,timeout=10)
    d.row_factory=sqlite3.Row;d.execute('PRAGMA foreign_keys=ON');d.execute('PRAGMA busy_timeout=10000')
    d.create_function('mm_digest',2,digest,deterministic=True)
    d.create_function('mm_artifact_valid',2,artifact_valid)
    d.create_function('mm_proposal_digest',3,proposal_digest,deterministic=True)
    return d

def event(d, action, bid, detail):
    d.execute('INSERT INTO mm_events(event_at,action,business_id,detail) VALUES(?,?,?,?)',(now(),action,bid,detail))


# v32 operational columns on businesses: quarantine + dedupe metadata.
# Added idempotently; existing rows keep NULL until classified.
BUSINESS_OPERATIONAL_COLUMNS = (
    ('suppression_reason', 'TEXT'),
    ('canonical_host', 'TEXT'),
    ('normalized_name', 'TEXT'),
)


def ensure_business_columns(d):
    """Add v32 business metadata columns to legacy databases, idempotently."""
    columns = {row[1] for row in d.execute('PRAGMA table_info(businesses)')}
    for name, sql_type in BUSINESS_OPERATIONAL_COLUMNS:
        if name not in columns:
            d.execute(f'ALTER TABLE businesses ADD COLUMN {name} {sql_type}')
            columns.add(name)
    return columns


def ensure_message_columns(d):
    """Idempotently add approval_status to messages/proposals."""
    cols = {r[1] for r in d.execute('PRAGMA table_info(mm_messages)')}
    if 'approval_status' not in cols:
        d.execute('ALTER TABLE mm_messages ADD COLUMN approval_status TEXT DEFAULT "DRAFT"')

    cols = {r[1] for r in d.execute('PRAGMA table_info(mm_proposals)')}
    if 'approval_status' not in cols:
        d.execute('ALTER TABLE mm_proposals ADD COLUMN approval_status TEXT DEFAULT "DRAFT"')


def ensure_contact_evidence_columns(d):
    """Migrate mm_contact_evidence from legacy schema to current schema idempotently.

    Legacy schema (pre-email-v2):
      id, business_id, address_or_channel, source, contact_permission_basis,
      permission_basis, permission_verified_by, do_not_contact, last_verified

    Current schema:
      id, business_id, recipient, source_url, checked_at, relevance,
      permission_basis, permission_verified_by, unsubscribe_state, confidence,
      capture_path, capture_hash, UNIQUE(business_id, recipient)
    """
    # Check if table exists
    if not d.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mm_contact_evidence'").fetchone():
        return  # Table doesn't exist yet; CREATE TABLE IF NOT EXISTS in schema will handle it

    cols = {row[1] for row in d.execute('PRAGMA table_info(mm_contact_evidence)')}

    # If table already has 'recipient' column, assume it's the current schema
    if 'recipient' in cols:
        # Ensure all current columns exist (idempotent)
        current_columns = {
            'recipient': 'TEXT NOT NULL',
            'source_url': 'TEXT NOT NULL',
            'checked_at': 'TEXT NOT NULL',
            'relevance': 'TEXT NOT NULL',
            'permission_basis': 'TEXT NOT NULL',
            'permission_verified_by': 'TEXT',
            'unsubscribe_state': "TEXT NOT NULL CHECK(unsubscribe_state IN ('none_recorded','unsubscribed','unknown'))",
            'confidence': 'REAL NOT NULL CHECK(confidence BETWEEN 0 AND 1)',
            'capture_path': 'TEXT NOT NULL',
            'capture_hash': 'TEXT NOT NULL',
        }
        for name, sql_type in current_columns.items():
            if name not in cols:
                # For NOT NULL columns, we need a default or to handle existing rows
                if 'NOT NULL' in sql_type:
                    d.execute(f'ALTER TABLE mm_contact_evidence ADD COLUMN {name} {sql_type} DEFAULT ""')
                else:
                    d.execute(f'ALTER TABLE mm_contact_evidence ADD COLUMN {name} {sql_type}')
        # Add unique constraint if not present (SQLite doesn't support ADD CONSTRAINT, so skip)
        return

    # Legacy schema detected: has 'address_or_channel' but not 'recipient'
    # Recreate table with current schema
    legacy_cols = {row[1] for row in d.execute('PRAGMA table_info(mm_contact_evidence)')}
    has_legacy = 'address_or_channel' in legacy_cols

    if has_legacy:
        # Drop ALL triggers that reference mm_contact_evidence (they may be on other tables
        # but reference mm_contact_evidence columns like c.recipient)
        for trigger_row in d.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND sql LIKE '%mm_contact_evidence%'"):
            trigger_name = trigger_row[0]
            d.execute(f'DROP TRIGGER IF EXISTS {trigger_name}')

        # Rename old table, create new one, migrate data
        d.execute('ALTER TABLE mm_contact_evidence RENAME TO mm_contact_evidence_legacy')
        # The CREATE TABLE IF NOT EXISTS in the main schema will create the new table
        # But we need to run it now since we're in the middle of migration
        d.execute('''
            CREATE TABLE mm_contact_evidence(
                id INTEGER PRIMARY KEY,
                business_id INTEGER NOT NULL REFERENCES businesses(id),
                recipient TEXT NOT NULL,
                source_url TEXT NOT NULL,
                checked_at TEXT NOT NULL,
                relevance TEXT NOT NULL,
                permission_basis TEXT NOT NULL,
                permission_verified_by TEXT,
                unsubscribe_state TEXT NOT NULL CHECK(unsubscribe_state IN ('none_recorded','unsubscribed','unknown')),
                confidence REAL NOT NULL CHECK(confidence BETWEEN 0 AND 1),
                capture_path TEXT NOT NULL,
                capture_hash TEXT NOT NULL,
                UNIQUE(business_id, recipient)
            )
        ''')
        # Migrate data from legacy table
        # Map legacy columns to new columns with sensible defaults
        d.execute('''
            INSERT INTO mm_contact_evidence(
                id, business_id, recipient, source_url, checked_at, relevance,
                permission_basis, permission_verified_by, unsubscribe_state, confidence,
                capture_path, capture_hash
            )
            SELECT
                id, business_id,
                COALESCE(address_or_channel, '') as recipient,
                COALESCE(source, '') as source_url,
                COALESCE(last_verified, datetime('now')) as checked_at,
                COALESCE(contact_permission_basis, 'legacy') as relevance,
                COALESCE(permission_basis, 'legacy') as permission_basis,
                permission_verified_by,
                'none_recorded' as unsubscribe_state,
                0.5 as confidence,
                '' as capture_path,
                '' as capture_hash
            FROM mm_contact_evidence_legacy
        ''')
        d.execute('DROP TABLE mm_contact_evidence_legacy')

def backup(r=None):
    r=Path(r or root());folder=r/'backups'/('mm-v2-'+dt.datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:6]);folder.mkdir(parents=True,mode=0o700)
    items=[]
    preserve = (
        Path('money-machine/config'),
        Path('money-machine/scripts'),
        Path('money-machine/supervisor'),
        Path('state'),
        Path('approval'),
    )
    for relative in preserve:
        source = r / relative
        if not source.exists():
            continue
        archive_name = str(relative).replace('/', '-') + '.tgz'
        p = folder / archive_name
        with tarfile.open(p, 'w:gz') as t:
            t.add(source, arcname=str(relative))
        items.append({'source':str(source),'path':str(p),'sha256':sha(p.read_bytes())})
    src=r/'database/money_machine.db';dest=folder/'money_machine.db'
    # A read-only open of a WAL-mode database can fail transiently under
    # concurrent access ("unable to open database file"). Retry with bounded
    # backoff, and fall back to an rw open purely so WAL recovery can run; the
    # backup API itself never writes to the source.
    last=None
    for attempt, readonly in ((1,True),(2,True),(3,False),(4,False)):
        try:
            s=connect(src,readonly=readonly);t=sqlite3.connect(dest);s.backup(t)
            if t.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('Backup failed integrity check')
            t.close();s.close();break
        except (sqlite3.OperationalError,ValueError) as ex:
            last=ex;time.sleep(0.25*attempt)
    else:
        raise ValueError('Backup could not read the source database: %s' % last)
    items.append({'source':str(src),'path':str(dest),'sha256':sha(dest.read_bytes())})
    (folder/'manifest.json').write_text(json.dumps({'created_at':now(),'items':items},indent=2))
    return folder

SCHEMA = '''
CREATE TABLE IF NOT EXISTS industries(id INTEGER PRIMARY KEY,name TEXT NOT NULL UNIQUE,region TEXT,market_notes TEXT,pain_score REAL DEFAULT 0,ability_to_pay_score REAL DEFAULT 0,recurring_revenue_score REAL DEFAULT 0,total_score REAL DEFAULT 0,evidence TEXT,last_reviewed TEXT,frontend_weakness_score REAL DEFAULT 0,backend_pain_score REAL DEFAULT 0,competition_score REAL DEFAULT 0,build_ease_score REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS businesses(id INTEGER PRIMARY KEY,name TEXT NOT NULL,industry_id INTEGER REFERENCES industries(id),region TEXT,public_website TEXT,source TEXT NOT NULL,discovered_at TEXT NOT NULL,current_status TEXT NOT NULL,is_dummy INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS audits(id INTEGER PRIMARY KEY,business_id INTEGER NOT NULL REFERENCES businesses(id),mobile_quality REAL,conversion_quality REAL,quote_flow REAL,booking_flow REAL,seo_basics REAL,trust_signals REAL,page_speed REAL,accessibility REAL,broken_paths TEXT,follow_up_quality REAL,crm_signal REAL,automation_opportunities TEXT,evidence TEXT NOT NULL,opportunity_score REAL,created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS experiments(id INTEGER PRIMARY KEY,hypothesis TEXT NOT NULL,target_segment TEXT,variable TEXT,expected_result TEXT,actual_result TEXT,decision TEXT,lesson TEXT,created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY,client_business_id INTEGER REFERENCES businesses(id),scope TEXT NOT NULL,repository TEXT,status TEXT NOT NULL,estimated_hours REAL,actual_hours REAL,delivery_date TEXT,qa_status TEXT,rollback_plan TEXT);
CREATE TABLE IF NOT EXISTS revenue(id INTEGER PRIMARY KEY,project_id INTEGER REFERENCES projects(id),quoted_nzd REAL NOT NULL DEFAULT 0,invoiced_nzd REAL NOT NULL DEFAULT 0,collected_nzd REAL NOT NULL DEFAULT 0,recurring_mrr_nzd REAL NOT NULL DEFAULT 0,costs_nzd REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS product_signals(id INTEGER PRIMARY KEY,repeated_problem TEXT NOT NULL,occurrence_count INTEGER NOT NULL DEFAULT 1,customers_affected INTEGER NOT NULL DEFAULT 0,willingness_to_pay_evidence TEXT,build_reusability REAL,productization_score REAL,next_test TEXT,last_updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS agent_runs(id INTEGER PRIMARY KEY,task TEXT NOT NULL,agent TEXT NOT NULL,model TEXT,cost_nzd REAL NOT NULL DEFAULT 0,duration_seconds REAL,output_quality REAL,outcome TEXT,failure_reason TEXT,created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS approval_events(id INTEGER PRIMARY KEY,action_type TEXT NOT NULL,object_type TEXT NOT NULL,object_id INTEGER,requested_at TEXT NOT NULL,approved INTEGER NOT NULL DEFAULT 0,approved_by TEXT,approved_at TEXT,notes TEXT);
CREATE TABLE IF NOT EXISTS pipeline_events(id INTEGER PRIMARY KEY,business_id INTEGER NOT NULL REFERENCES businesses(id),stage TEXT NOT NULL,event_at TEXT NOT NULL,detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS offers(id INTEGER PRIMARY KEY AUTOINCREMENT,business_id INTEGER,problem TEXT NOT NULL,proposed_outcome TEXT NOT NULL,implementation_scope TEXT NOT NULL,price_test REAL,estimated_delivery_effort REAL,expected_value REAL,offer_score REAL DEFAULT 0,draft TEXT NOT NULL DEFAULT '',external_send_approved INTEGER DEFAULT 0,created_at TEXT NOT NULL DEFAULT '',FOREIGN KEY (business_id) REFERENCES businesses(id));
CREATE TABLE IF NOT EXISTS outreach(id INTEGER PRIMARY KEY AUTOINCREMENT,offer_id INTEGER,draft TEXT NOT NULL,approved_by_human INTEGER DEFAULT 0,sent_at TEXT,reply_status TEXT,reply_class TEXT,next_action TEXT,unsubscribe_status TEXT,FOREIGN KEY (offer_id) REFERENCES offers(id));
CREATE TABLE IF NOT EXISTS data_quality_flags(id INTEGER PRIMARY KEY,object_type TEXT NOT NULL,object_id INTEGER NOT NULL,flag TEXT NOT NULL,reason TEXT NOT NULL,created_at TEXT NOT NULL,resolved INTEGER NOT NULL DEFAULT 0,UNIQUE(object_type, object_id, flag));
CREATE TABLE IF NOT EXISTS contacts(id INTEGER PRIMARY KEY AUTOINCREMENT,business_id INTEGER,contact_name TEXT,role TEXT,address_or_channel TEXT,source TEXT,contact_permission_basis TEXT,do_not_contact INTEGER DEFAULT 0,last_verified TEXT,FOREIGN KEY (business_id) REFERENCES businesses(id));
CREATE TABLE IF NOT EXISTS campaign_configs(id INTEGER PRIMARY KEY,campaign_id TEXT NOT NULL UNIQUE,name TEXT,description TEXT,config TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS source_quality_metrics(id INTEGER PRIMARY KEY,business_id INTEGER NOT NULL REFERENCES businesses(id),evidence_sources_count INTEGER DEFAULT 0,unique_evidence_sources INTEGER DEFAULT 0,duplicate_business_records INTEGER DEFAULT 0,pipeline_history_length INTEGER DEFAULT 0,total_research_time_seconds INTEGER DEFAULT 0,is_data_stale INTEGER DEFAULT 0,quality_score REAL DEFAULT 0,latest_update TEXT,measured_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS campaign_businesses(id INTEGER PRIMARY KEY,campaign_id TEXT NOT NULL,business_id INTEGER NOT NULL REFERENCES businesses(id),assigned_at TEXT NOT NULL,last_researched TEXT,research_allocation INTEGER DEFAULT 180,FOREIGN KEY (campaign_id) REFERENCES campaign_configs(campaign_id),UNIQUE(campaign_id, business_id));
CREATE TABLE IF NOT EXISTS opportunity_tracking(id INTEGER PRIMARY KEY,business_id INTEGER NOT NULL REFERENCES businesses(id),opportunity_type TEXT NOT NULL,discovery_angle TEXT NOT NULL,confidence_score REAL NOT NULL,discovery_timestamp TEXT NOT NULL,pipeline_state TEXT NOT NULL,campaign_id TEXT,recipe_id TEXT,supported_signals TEXT,evidence_sources TEXT,shortlist_eligible INTEGER NOT NULL DEFAULT 0,created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS opportunity_evidence(id INTEGER PRIMARY KEY,opportunity_id INTEGER NOT NULL REFERENCES opportunity_tracking(id),evidence_type TEXT NOT NULL,evidence_data TEXT NOT NULL,source_url TEXT,timestamp TEXT NOT NULL,relevance_score REAL NOT NULL,created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pipeline_transitions(id INTEGER PRIMARY KEY,business_id INTEGER NOT NULL REFERENCES businesses(id),from_state TEXT NOT NULL,to_state TEXT NOT NULL,transition_reason TEXT NOT NULL,transition_actor TEXT NOT NULL,evidence TEXT,timestamp TEXT NOT NULL,loop_transition INTEGER NOT NULL DEFAULT 0);

CREATE TABLE IF NOT EXISTS mm_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL, backup_path TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS mm_events(id INTEGER PRIMARY KEY,event_at TEXT NOT NULL,action TEXT NOT NULL,business_id INTEGER NOT NULL REFERENCES businesses(id),detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS mm_evidence(id INTEGER PRIMARY KEY,business_id INTEGER NOT NULL REFERENCES businesses(id),url TEXT NOT NULL,observation TEXT NOT NULL,limitation TEXT NOT NULL,checked_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS mm_deals(business_id INTEGER PRIMARY KEY REFERENCES businesses(id),stage TEXT NOT NULL DEFAULT 'DISCOVERED',next_action TEXT,last_contact TEXT,due TEXT,updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS mm_cash(id INTEGER PRIMARY KEY,business_id INTEGER NOT NULL REFERENCES businesses(id),amount_cents INTEGER NOT NULL,receipt TEXT NOT NULL UNIQUE,received_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS mm_holds(business_id INTEGER PRIMARY KEY REFERENCES businesses(id),reason TEXT NOT NULL,created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS mm_suppression(id INTEGER PRIMARY KEY,address TEXT NOT NULL,reason TEXT NOT NULL,created_at TEXT NOT NULL,UNIQUE(address));
CREATE TABLE IF NOT EXISTS mm_messages(id INTEGER PRIMARY KEY,business_id INTEGER NOT NULL REFERENCES businesses(id),evidence_id INTEGER NOT NULL REFERENCES mm_evidence(id),recipient TEXT NOT NULL,body TEXT NOT NULL,digest TEXT NOT NULL,kind TEXT NOT NULL CHECK(kind IN ('initial','followup')),parent_id INTEGER REFERENCES mm_messages(id),created_at TEXT NOT NULL,approved_hash TEXT,approved_by TEXT,approval_ref TEXT,permission_basis TEXT,sent_at TEXT,send_receipt TEXT,invalidated_reason TEXT,reply TEXT);
CREATE TABLE IF NOT EXISTS mm_evidence_meta(evidence_id INTEGER PRIMARY KEY REFERENCES mm_evidence(id),status TEXT NOT NULL CHECK(status IN ('verified','refuted','partial','unverified')),method TEXT NOT NULL,confidence REAL NOT NULL CHECK(confidence BETWEEN 0 AND 1),claim_type TEXT NOT NULL,commercial_relevance TEXT NOT NULL,expires_at TEXT NOT NULL,capture_path TEXT NOT NULL,capture_hash TEXT NOT NULL,verified_by TEXT NOT NULL,verification_count INTEGER NOT NULL CHECK(verification_count>0));
CREATE TABLE IF NOT EXISTS mm_contact_evidence(id INTEGER PRIMARY KEY,business_id INTEGER NOT NULL REFERENCES businesses(id),recipient TEXT NOT NULL,source_url TEXT NOT NULL,checked_at TEXT NOT NULL,relevance TEXT NOT NULL,permission_basis TEXT NOT NULL,permission_verified_by TEXT,unsubscribe_state TEXT NOT NULL CHECK(unsubscribe_state IN ('none_recorded','unsubscribed','unknown')),confidence REAL NOT NULL CHECK(confidence BETWEEN 0 AND 1),capture_path TEXT NOT NULL,capture_hash TEXT NOT NULL,UNIQUE(business_id,recipient));
CREATE TABLE IF NOT EXISTS mm_demo_qa(business_id INTEGER PRIMARY KEY REFERENCES businesses(id),path TEXT NOT NULL,file_hash TEXT NOT NULL,score INTEGER NOT NULL CHECK(score BETWEEN 0 AND 100),checks_json TEXT NOT NULL,passed INTEGER NOT NULL CHECK(passed IN (0,1)),checked_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS mm_proposals(id INTEGER PRIMARY KEY,business_id INTEGER NOT NULL REFERENCES businesses(id),evidence_id INTEGER NOT NULL REFERENCES mm_evidence(id),recipient TEXT NOT NULL,body TEXT NOT NULL,price_cents INTEGER NOT NULL CHECK(price_cents>0),digest TEXT NOT NULL UNIQUE,created_at TEXT NOT NULL,approved_hash TEXT,approved_by TEXT,approval_ref TEXT,permission_basis TEXT,sent_at TEXT,send_receipt TEXT,invalidated_reason TEXT);
CREATE TABLE IF NOT EXISTS mm_receipts(id INTEGER PRIMARY KEY,kind TEXT NOT NULL CHECK(kind IN ('send','proposal_send','payment','refund','reply','approval')),business_id INTEGER NOT NULL REFERENCES businesses(id),object_id INTEGER,source_system TEXT NOT NULL,external_id TEXT NOT NULL,artifact_path TEXT NOT NULL,artifact_hash TEXT NOT NULL,content_hash TEXT,amount_cents INTEGER,currency TEXT NOT NULL DEFAULT 'NZD',verified_by TEXT NOT NULL,verified_at TEXT NOT NULL,occurred_at TEXT NOT NULL,UNIQUE(source_system,external_id),UNIQUE(artifact_hash,kind));
CREATE TABLE IF NOT EXISTS mm_refunds(id INTEGER PRIMARY KEY,payment_id INTEGER NOT NULL REFERENCES mm_cash(id),amount_cents INTEGER NOT NULL CHECK(amount_cents>0),receipt TEXT NOT NULL UNIQUE,created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS mm_scores(business_id INTEGER PRIMARY KEY REFERENCES businesses(id),evidence_id INTEGER NOT NULL REFERENCES mm_evidence(id),inputs_json TEXT NOT NULL,computed_json TEXT NOT NULL,calculated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS mm_jobs(job_key TEXT PRIMARY KEY,kind TEXT NOT NULL,business_id INTEGER REFERENCES businesses(id),state TEXT NOT NULL CHECK(state IN ('pending','running','failed','completed')),checkpoint TEXT NOT NULL DEFAULT '{}',attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 3),lease_until TEXT,updated_at TEXT NOT NULL,error TEXT);
CREATE TABLE IF NOT EXISTS mm_model_invocations(id INTEGER PRIMARY KEY,run_key TEXT NOT NULL UNIQUE,model TEXT NOT NULL,provider TEXT NOT NULL,purpose_hash TEXT NOT NULL,status TEXT NOT NULL CHECK(status IN ('blocked','started','failed','completed')),model_calls INTEGER NOT NULL DEFAULT 0 CHECK(model_calls>=0),input_tokens INTEGER,output_tokens INTEGER,cost_usd REAL NOT NULL DEFAULT 0 CHECK(cost_usd=0),created_at TEXT NOT NULL,finished_at TEXT,error TEXT);
CREATE TABLE IF NOT EXISTS mm_experiments(id INTEGER PRIMARY KEY,business_id INTEGER NOT NULL REFERENCES businesses(id),message_id INTEGER NOT NULL UNIQUE REFERENCES mm_messages(id),industry TEXT NOT NULL,problem TEXT NOT NULL,offer TEXT NOT NULL,price_band TEXT NOT NULL,style TEXT NOT NULL,demo_type TEXT NOT NULL,variant TEXT NOT NULL,created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS mm_email_drafts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  message_id INTEGER NOT NULL REFERENCES mm_messages(id),
  business_id INTEGER NOT NULL REFERENCES businesses(id),
  recipient TEXT NOT NULL,
  draft_body TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('DRAFT_READY', 'APPROVED', 'INVALIDATED')),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS mm_email_drafts_message ON mm_email_drafts(message_id);


CREATE INDEX IF NOT EXISTS mm_evidence_business_date ON mm_evidence(business_id,checked_at DESC);
CREATE INDEX IF NOT EXISTS mm_message_business ON mm_messages(business_id,kind,sent_at);
CREATE INDEX IF NOT EXISTS mm_event_business_time ON mm_events(business_id,event_at);
CREATE INDEX IF NOT EXISTS mm_receipt_object ON mm_receipts(kind,business_id,object_id);
CREATE INDEX IF NOT EXISTS mm_deal_queue ON mm_deals(stage,due);
CREATE UNIQUE INDEX IF NOT EXISTS mm_one_initial ON mm_messages(business_id) WHERE kind='initial';
CREATE UNIQUE INDEX IF NOT EXISTS mm_unique_send_receipt ON mm_messages(send_receipt) WHERE send_receipt IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS mm_unique_proposal_receipt ON mm_proposals(send_receipt) WHERE send_receipt IS NOT NULL;
'''

def migrate(d, backup_path):
    manifest=Path(backup_path)/'manifest.json'
    if not manifest.is_file():raise ValueError('Verified backup required before migration')
    doc=json.loads(manifest.read_text())
    for item in doc['items']:
        p=Path(item.get('path',item.get('backup','')))
        if not p.is_file() or sha(p.read_bytes())!=item['sha256']:raise ValueError('Backup checksum mismatch')
    # Apply schema first, then migrate legacy tables, then apply triggers.
    # This order ensures legacy tables are upgraded before triggers reference new columns.
    try:
        d.executescript('BEGIN IMMEDIATE;\n' + SCHEMA)
        # Ensure schema evolution for tables that may have legacy schemas
        ensure_business_columns(d)
        ensure_message_columns(d)
        ensure_contact_evidence_columns(d)
        d.executescript(TRIGGERS)
        d.execute('INSERT OR IGNORE INTO mm_migrations VALUES(2,?,?)',(now(),str(backup_path)))
        d.commit()
    except (sqlite3.Error, ValueError, OSError):
        d.rollback()
        raise

# Load schema and triggers from versioned migration files
try:
    from .database.migration_loader import load_schema, load_triggers
except ImportError:
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from database.migration_loader import load_schema, load_triggers

SCHEMA = load_schema()
TRIGGERS = load_triggers()









def business(d,bid):
    b=d.execute('SELECT * FROM businesses WHERE id=? AND is_dummy=0',(bid,)).fetchone()
    if not b:raise ValueError('Real business ID required')
    return b

def eligible(d,bid,address=None):
    business(d,bid)
    if d.execute('SELECT 1 FROM mm_holds WHERE business_id=?',(bid,)).fetchone() or d.execute("SELECT 1 FROM mm_deals WHERE business_id=? AND stage='SUPPRESSED'",(bid,)).fetchone():raise ValueError('Suppressed business / unresolved legacy hold')
    if address is None:return
    from mm_email import normalize_email
    address,error=normalize_email(address)
    if error:raise ValueError(error)
    lookup=address.casefold()
    if address.count('@')!=1 or any(x.isspace() for x in address) or any(x in address for x in '<>,;'):raise ValueError('One email address required')
    if d.execute('SELECT 1 FROM mm_suppression WHERE lower(trim(address))=?',(lookup,)).fetchone() or d.execute('SELECT 1 FROM contacts WHERE lower(trim(address_or_channel))=? AND do_not_contact=1',(lookup,)).fetchone():raise ValueError('Suppressed recipient')
    if d.execute("SELECT 1 FROM outreach WHERE instr(lower(draft),?)>0 AND (sent_at IS NOT NULL OR lower(coalesce(unsubscribe_status,''))='unsubscribed')",(lookup,)).fetchone():raise ValueError('Unreconciled legacy contact')
    return address

def artifact_valid(path, expected):
    try:
        p=Path(path);return p.is_file() and bool(p.stat().st_size) and sha(p.read_bytes())==expected
    except OSError:return False

def evidence(d,eid,bid,allow_partial=False):
    e=d.execute('SELECT e.*,m.status,m.confidence,m.expires_at,m.capture_path,m.capture_hash,m.method FROM mm_evidence e LEFT JOIN mm_evidence_meta m ON m.evidence_id=e.id WHERE e.id=? AND e.business_id=?',(eid,bid)).fetchone()
    if not e or not fresh(e['checked_at']):raise ValueError('Missing, future-dated or stale evidence')
    if eid != latest_evidence(d,bid):raise ValueError('A newer evidence check supersedes this packet')
    if e['status'] not in (('verified','partial') if allow_partial else ('verified',)):raise ValueError('Commercial claim is unverified, partial or refuted')
    if timestamp(e['expires_at'])<dt.datetime.now(UTC) or e['confidence']<0.7:raise ValueError('Evidence expired or below confidence threshold')
    if not artifact_valid(e['capture_path'],e['capture_hash']):raise ValueError('Evidence capture missing or modified')
    return e

def latest_evidence(d,bid):
    e=d.execute('SELECT id FROM mm_evidence WHERE business_id=? ORDER BY julianday(checked_at) DESC,id DESC LIMIT 1',(bid,)).fetchone()
    if not e:raise ValueError('Dated evidence required')
    return e[0]

def opportunity_score_6_component(supported_problem,evidence_to_solution_fit,business_and_campaign_fit,bounded_delivery_feasibility,evidence_quality_freshness,supported_reason_to_act_now):
    """Return a deterministic 0–100 score; it never changes state or sends."""
    components={
        'supported_problem':(supported_problem,25),
        'evidence_to_solution_fit':(evidence_to_solution_fit,20),
        'business_and_campaign_fit':(business_and_campaign_fit,20),
        'bounded_delivery_feasibility':(bounded_delivery_feasibility,15),
        'evidence_quality_freshness':(evidence_quality_freshness,10),
        'supported_reason_to_act_now':(supported_reason_to_act_now,10),
    }
    breakdown={}
    for name,(value,weight) in components.items():
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not 0<=value<=1:raise ValueError(name+' must be a number from 0 to 1')
        breakdown[name]=round(value*weight,2)
    score_value=round(sum(breakdown.values()),2)
    return {'score':score_value,'is_shortlist':score_value>=65,'components':breakdown,'threshold':65,'basis':'Deterministic score; human review remains required.'}

def readiness(d,bid,eid,address):
    reasons=[]
    for check in (lambda:eligible(d,bid,address),lambda:evidence(d,eid,bid)):
        try:check()
        except ValueError as e:reasons.append(str(e))
    c=d.execute('SELECT * FROM mm_contact_evidence WHERE business_id=? AND lower(recipient)=?',(bid,address.strip().lower())).fetchone()
    if not c or not fresh(c['checked_at']) or not artifact_valid(c['capture_path'],c['capture_hash']):reasons.append('Fresh contact source capture required')
    elif not c['permission_verified_by'] or not c['permission_basis'] or c['unsubscribe_state']!='none_recorded' or c['confidence']<0.7:reasons.append('Human-verified relevance and contact permission required')
    q=d.execute('SELECT * FROM mm_demo_qa WHERE business_id=?',(bid,)).fetchone()
    if not q or not q['passed'] or q['score']<80 or not fresh(q['checked_at']) or not artifact_valid(q['path'],q['file_hash']):reasons.append('Current demo QA at least 80/100 required')
    if d.execute("SELECT 1 FROM sqlite_master WHERE name='email_policy' AND type='table'").fetchone():
        mode=d.execute('SELECT mode FROM email_policy WHERE id=1').fetchone()[0]
        if mode!='shadow':
            from mm_email_store import require_email
            try:require_email(d,bid,address)
            except ValueError as e:reasons.append(str(e))
    return reasons

def record_evidence(d,bid,url,observation,limitation,path,status,method,confidence,claim_type='observed_fact',relevance='Unquantified',verifier='local review',days=7):
    if claim_type not in CLAIM_TYPES:raise ValueError('Known claim type required')
    business(d,bid);public_url(url);p=Path(path).resolve()
    if not p.is_file() or not p.stat().st_size:raise ValueError('Nonempty evidence capture required')
    if days<1 or days>7:raise ValueError('Evidence expiry must be 1-7 days')
    c=d.execute('INSERT INTO mm_evidence(business_id,url,observation,limitation,checked_at) VALUES(?,?,?,?,?)',(bid,url,observation,limitation,now()));eid=c.lastrowid
    d.execute('INSERT INTO mm_evidence_meta VALUES(?,?,?,?,?,?,?,?,?,?,?)',(eid,status,method,confidence,claim_type,relevance,(dt.datetime.now(UTC)+dt.timedelta(days=days)).isoformat(),str(p),sha(p.read_bytes()),verifier,1))
    # New checks invalidate old approvals; packets must bind to latest evidence.
    d.execute('UPDATE mm_messages SET approved_hash=NULL,approval_ref=NULL WHERE business_id=?',(bid,))
    d.execute('UPDATE mm_proposals SET approved_hash=NULL,approval_ref=NULL WHERE business_id=?',(bid,))
    event(d,'evidence_recorded',bid,json.dumps({'id':eid,'status':status,'method':method}));return eid

def record_contact(d,bid,address,url,path,relevance,permission_basis='Unconfirmed',permission_verified_by=None):
    from mm_email_store import require_email
    selected=require_email(d,bid,address)
    address=eligible(d,bid,address);public_url(url);p=Path(path).resolve()
    if not p.is_file() or not p.stat().st_size:raise ValueError('Nonempty selected-email source capture required')
    if not d.execute('SELECT 1 FROM email_evidence WHERE candidate_id=? AND url=? AND capture_path=? AND evidence_hash=?',(selected['candidate_id'],url,str(p),sha(p.read_bytes()))).fetchone():raise ValueError('Contact capture must match the selected email provenance')
    existing=d.execute('SELECT unsubscribe_state FROM mm_contact_evidence WHERE business_id=? AND lower(recipient)=?',(bid,address.casefold())).fetchone()
    if existing and existing[0]=='unsubscribed':raise ValueError('Unsubscribed contact cannot be reset by discovery')
    confidence=d.execute('SELECT confidence_score FROM email_verifications WHERE id=?',(selected['verification_id'],)).fetchone()[0]/100
    d.execute('INSERT INTO mm_contact_evidence(business_id,recipient,source_url,checked_at,relevance,permission_basis,permission_verified_by,unsubscribe_state,confidence,capture_path,capture_hash) VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(business_id,recipient) DO UPDATE SET source_url=excluded.source_url,checked_at=excluded.checked_at,relevance=excluded.relevance,permission_basis=excluded.permission_basis,permission_verified_by=excluded.permission_verified_by,confidence=excluded.confidence,capture_path=excluded.capture_path,capture_hash=excluded.capture_hash',(bid,address,url,now(),relevance,permission_basis,permission_verified_by,'none_recorded',confidence,str(p),sha(p.read_bytes())))
    d.execute('UPDATE mm_messages SET approved_hash=NULL,approval_ref=NULL WHERE business_id=?',(bid,));d.execute('UPDATE mm_proposals SET approved_hash=NULL,approval_ref=NULL WHERE business_id=?',(bid,))
    event(d,'contact_source_recorded',bid,url)

def change_stage(d,bid,stage,action,due=None):
    business(d,bid)
    if stage not in STAGES:raise ValueError('Unknown canonical stage')
    if stage!='SUPPRESSED':eligible(d,bid)
    if due:dt.date.fromisoformat(due)
    if stage in ('DRAFT_READY','AWAITING_APPROVAL','APPROVED_TO_SEND','PROPOSAL_READY'):
        table='mm_proposals' if stage=='PROPOSAL_READY' else 'mm_messages'
        m=d.execute(f'SELECT * FROM {table} WHERE business_id=? AND invalidated_reason IS NULL ORDER BY id DESC LIMIT 1',(bid,)).fetchone()
        if not m:raise ValueError('Valid packet required')
        reasons=readiness(d,bid,m['evidence_id'],m['recipient'])
        if reasons:raise ValueError('; '.join(reasons))
        if stage=='APPROVED_TO_SEND' and not m['approved_hash']:raise ValueError('Human approval required')
    if stage=='VERIFIED':evidence(d,latest_evidence(d,bid),bid)
    if stage in ('REPLIED','CALL_OR_DISCOVERY') and not d.execute("SELECT 1 FROM mm_receipts WHERE business_id=? AND kind='reply'",(bid,)).fetchone():raise ValueError('External reply evidence required')
    d.execute('UPDATE mm_deals SET stage=?,next_action=?,due=?,updated_at=? WHERE business_id=?',(stage,action,due,now(),bid))

def create_draft(d,bid,address,body,parent=None):
    from mm_outreach import require_copy
    require_copy(body,initial=not parent)
    address=eligible(d,bid,address);eid=latest_evidence(d,bid);evidence(d,eid,bid)
    from mm_email_store import require_email
    require_email(d,bid,address)
    if len(body)<80:raise ValueError('Complete draft required')
    if parent:
        m=d.execute('SELECT * FROM mm_messages WHERE id=?',(parent,)).fetchone()
        if not m or m['business_id']!=bid or m['recipient']!=address or not m['sent_at'] or not m['send_receipt'] or m['reply'] or m['kind']!='initial' or dt.datetime.now(UTC)-timestamp(m['sent_at'])<dt.timedelta(days=7):raise ValueError('One due, unreplied initial send required')
    c=d.execute('INSERT INTO mm_messages(business_id,evidence_id,recipient,body,digest,kind,parent_id,created_at) VALUES(?,?,?,?,?,?,?,?)',(bid,eid,address,body,digest(address,body),'followup' if parent else 'initial',parent,now()))
    event(d,'draft',bid,str(c.lastrowid));return c.lastrowid

def create_proposal(d,bid,address,body,price_cents):
    from mm_outreach import require_copy
    require_copy(body,initial=False)
    address=eligible(d,bid,address);eid=latest_evidence(d,bid);evidence(d,eid,bid)
    from mm_email_store import require_email
    require_email(d,bid,address)
    if type(price_cents)!=int or price_cents<=0:raise ValueError('Positive whole cents required')
    c=d.execute('INSERT INTO mm_proposals(business_id,evidence_id,recipient,body,price_cents,digest,created_at) VALUES(?,?,?,?,?,?,?)',(bid,eid,address,body,price_cents,proposal_digest(address,body,price_cents),now()));event(d,'proposal_draft',bid,str(c.lastrowid));return c.lastrowid

def approve(d,oid,body,by,approval_receipt,proposal=False):
    table='mm_proposals' if proposal else 'mm_messages';m=d.execute(f'SELECT * FROM {table} WHERE id=?',(oid,)).fetchone()
    if not m or m['sent_at'] or m['invalidated_reason']:raise ValueError('Valid unsent packet required')
    if m['body']!=body:raise ValueError('Revise draft separately; approval must match exact stored body')
    from mm_outreach import require_copy
    require_copy(body,initial=not proposal and m['kind']=='initial')
    reasons=readiness(d,m['business_id'],m['evidence_id'],m['recipient'])
    if reasons:raise ValueError('; '.join(reasons))
    if len(by.strip())<2 or '[' in body or 'reply' not in body.lower() or not any(s in body.lower() for s in ('no thanks','unsubscribe')):raise ValueError('Complete human identity and opt-out required')
    h=proposal_digest(m['recipient'],body,m['price_cents']) if proposal else digest(m['recipient'],body)
    r=receipt(d,approval_receipt,'approval',m['business_id'],oid,h)
    if r['verified_by']!=by:raise ValueError('Approval evidence approver mismatch')
    d.execute(f'UPDATE {table} SET approved_hash=?,approved_by=?,approval_ref=?,permission_basis=? WHERE id=?',(h,by,str(approval_receipt),'See verified contact evidence',oid));event(d,'human_approval_recorded',m['business_id'],str(approval_receipt))

def receipt(d,rid,kind,bid,oid=None,content_hash=None):
    r=d.execute('SELECT * FROM mm_receipts WHERE id=?',(rid,)).fetchone()
    if not r or r['kind']!=kind or r['business_id']!=bid or (oid is not None and r['object_id']!=oid) or (content_hash is not None and r['content_hash']!=content_hash):raise ValueError('Matching verified receipt required')
    if not artifact_valid(r['artifact_path'],r['artifact_hash']):raise ValueError('Receipt artifact missing or changed')
    return r

def import_receipt(d,path):
    """Import an operator-reviewed evidence envelope, never a bare receipt string.
    The importer records attestation, not a claim of independent bank/mail access.
    """
    p=Path(path).resolve();a=json.loads(p.read_text());required=['kind','business_id','source_system','external_id','artifact_path','artifact_hash','verified_by','verified_at','occurred_at','verification_note']
    if any(not a.get(k) for k in required):raise ValueError('Complete provider evidence and human verification envelope required')
    if len(a['verification_note'])<40 or not fresh(a['verified_at'],7) or timestamp(a['occurred_at'])>dt.datetime.now(UTC):raise ValueError('Current human verification, evidence note and nonfuture event required')
    business(d,a['business_id'])
    if not artifact_valid(a['artifact_path'],a['artifact_hash']):raise ValueError('Evidence artifact hash mismatch')
    if a['source_system'].lower() in ('manual','test','fixture','unknown','none'):raise ValueError('External source system required')
    c=d.execute('INSERT INTO mm_receipts(kind,business_id,object_id,source_system,external_id,artifact_path,artifact_hash,content_hash,amount_cents,currency,verified_by,verified_at,occurred_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',tuple(a.get(k) for k in ['kind','business_id','object_id','source_system','external_id','artifact_path','artifact_hash','content_hash','amount_cents'])+(a.get('currency','NZD'),a['verified_by'],a['verified_at'],a['occurred_at']))
    event(d,'evidence_attestation_imported',a['business_id'],str(c.lastrowid));return c.lastrowid

def record_sent(d,oid,rid,proposal=False):
    table='mm_proposals' if proposal else 'mm_messages';m=d.execute(f'SELECT * FROM {table} WHERE id=?',(oid,)).fetchone()
    if not m or m['sent_at'] or m['invalidated_reason']:raise ValueError('Unsent valid packet required')
    from mm_outreach import require_copy
    require_copy(m['body'],initial=not proposal and m['kind']=='initial')
    reasons=readiness(d,m['business_id'],m['evidence_id'],m['recipient'])
    if reasons:raise ValueError('; '.join(reasons))
    h=proposal_digest(m['recipient'],m['body'],m['price_cents']) if proposal else digest(m['recipient'],m['body'])
    if m['approved_hash']!=h:raise ValueError('Exact approval required')
    receipt(d,m['approval_ref'],'approval',m['business_id'],oid,h)
    r=receipt(d,rid,'proposal_send' if proposal else 'send',m['business_id'],oid,h)
    d.execute(f'UPDATE {table} SET sent_at=?,send_receipt=? WHERE id=?',(r['occurred_at'],str(rid),oid))
    change_stage(d,m['business_id'],'PROPOSAL_SENT' if proposal else 'SENT','Review actual reply; no automatic follow-up')
    event(d,'verified_send_recorded',m['business_id'],str(rid))

def cash(d,bid,cents,rid):
    if type(cents)!=int or cents<=0:raise ValueError('Positive whole cents required')
    r=receipt(d,rid,'payment',bid)
    if r['amount_cents']!=cents or r['currency']!='NZD':raise ValueError('Payment amount or currency mismatch')
    d.execute('INSERT INTO mm_cash(business_id,amount_cents,receipt,received_at) VALUES(?,?,?,?)',(bid,cents,str(rid),r['occurred_at']));event(d,'payment_recorded',bid,str(rid))

def refund(d,pid,cents,rid):
    p=d.execute('SELECT * FROM mm_cash WHERE id=?',(pid,)).fetchone()
    if not p:raise ValueError('Payment required')
    receipt(d,rid,'refund',p['business_id'],pid)
    d.execute('INSERT INTO mm_refunds(payment_id,amount_cents,receipt,created_at) VALUES(?,?,?,?)',(pid,cents,str(rid),now()))
