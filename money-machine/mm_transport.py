"""Canonical P14 review-only transport boundary.

Live email is handled separately by the owner-reviewed Gmail pilot.
A review packet is not permission to send.
"""
from __future__ import annotations

import json
from pathlib import Path

import mm_core as core


def load_config(path=None):
    expected_dir = Path(__file__).resolve().parent / "config"
    if path is None:
        path = expected_dir / "transport.json"
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(expected_dir):
        raise ValueError(f"Config path escapes allowed directory: {resolved}")
    doc = json.loads(resolved.read_text(encoding="utf-8"))
    required = {
        "version",
        "enabled",
        "provider",
        "daily_cap",
        "requires_exact_approval",
        "requires_verified_recipient",
        "requires_suppression_check",
        "external_send_allowed",
    }
    if set(doc) != required:
        raise ValueError("Transport config must use the canonical schema")
    if doc["provider"] != "none":
        raise ValueError("No live provider is approved for v32 transport")
    if doc["enabled"] is not False or doc["external_send_allowed"] is not False:
        raise ValueError("v32 'none' transport must remain disabled")
    if type(doc["daily_cap"]) is not int or doc["daily_cap"] != 0:
        raise ValueError("Disabled transport daily_cap must be 0")
    if not all(
        doc[name] is True
        for name in (
            "requires_exact_approval",
            "requires_verified_recipient",
            "requires_suppression_check",
        )
    ):
        raise ValueError("Mandatory transport safety gates cannot be disabled")

    return doc


def status(path=None):
    config = load_config(path)
    return {
        "checked_at": core.now(),
        "mode": "DRAFT_ONLY",
        "provider": config["provider"],
        "enabled": False,
        "external_send_allowed": False,
        "daily_cap": 0,
        "network_send_implementation": False,
        "approval_required": True,
        "reason": "This transport is review-only.",
    }


def dispatch(*, execute):
    """Keep the legacy command available without exposing any live send path."""
    if execute:
        raise ValueError("v32 transport is review-only; live dispatch is blocked")
    return {"status": "DRY_RUN", "note": "Review only; no message was sent."}


def preflight_packet(packet):
    """Validate that a packet remains review-only; never transmit it."""
    if not isinstance(packet, dict):
        raise ValueError("packet object required")
    failures = []
    if packet.get("approval_status") != "HUMAN_APPROVAL_REQUIRED":
        failures.append("packet_not_in_human_approval_state")
    if packet.get("send_enabled") is not False:
        failures.append("packet_send_enabled")
    if packet.get("external_send_allowed") is not False:
        failures.append("packet_external_send_allowed")
    if packet.get("outbound_sent") != 0:
        failures.append("packet_claims_outbound_send")
    return {
        "passed": not failures,
        "failures": failures,
        "external_send_allowed": False,
        "network_calls": 0,
        "checked_at": core.now(),
    }


def enable_send(d, business_id, transport, confirm):
    """Enable send transport for a business (operator-only, requires explicit confirmation)."""
    if not confirm:
        raise ValueError("Explicit confirmation required (--confirm)")
    if transport not in ("gmail", "outlook", "smtp"):
        raise ValueError("Transport must be one of: gmail, outlook, smtp")

    # Verify business exists and is in READY_TO_SEND state
    item = d.execute(
        "SELECT state FROM pipeline_items WHERE business_id=?", (business_id,)
    ).fetchone()
    if not item:
        raise ValueError(f"Business {business_id} not in pipeline")
    if item['state'] != 'READY_TO_SEND':
        raise ValueError(f"Business {business_id} not in READY_TO_SEND state (current: {item['state']})")

    # Check for transport config table
    d.execute("""
        CREATE TABLE IF NOT EXISTS mm_transport_config(
            business_id INTEGER PRIMARY KEY REFERENCES businesses(id),
            transport TEXT NOT NULL,
            enabled_at TEXT NOT NULL,
            enabled_by TEXT NOT NULL,
            confirmed INTEGER NOT NULL DEFAULT 1
        )
    """)
    # Migration: add confirmed column if it doesn't exist
    config_cols = {r[1] for r in d.execute('PRAGMA table_info(mm_transport_config)')}
    if 'confirmed' not in config_cols:
        d.execute("ALTER TABLE mm_transport_config ADD COLUMN confirmed INTEGER NOT NULL DEFAULT 1")

    ts = core.now()
    d.execute("""
        INSERT INTO mm_transport_config(business_id, transport, enabled_at, enabled_by, confirmed)
        VALUES(?,?,?,'operator',1)
        ON CONFLICT(business_id) DO UPDATE SET transport=excluded.transport, enabled_at=excluded.enabled_at
    """, (business_id, transport, core.now()))

    return {
        "business_id": business_id,
        "transport": transport,
        "enabled": True,
        "enabled_at": core.now(),
        "confirmation": "explicit",
    }


def execute_send(d, business_id):
    """Execute send for a business (requires enabled transport and APPROVED_TO_SEND state)."""
    # Check transport config
    config = d.execute(
        "SELECT * FROM mm_transport_config WHERE business_id=?", (business_id,)
    ).fetchone()
    if not config:
        raise ValueError("Send not enabled for this business. Run 'send-enable' first.")

    # Verify pipeline state
    item = d.execute(
        "SELECT state FROM pipeline_items WHERE business_id=?", (business_id,)
    ).fetchone()
    if not item or item['state'] != 'READY_TO_SEND':
        raise ValueError(f"Business not in sendable state (current: {item['state'] if item else 'NOT_IN_PIPELINE'})")

    # Check approval gate
    import mm_approval as appr
    appr.migrate(d)
    ev = appr.evaluate(d, business_id)
    if not ev['all_passed']:
        raise ValueError("Not all approval gates passed")

    # Generate idempotency key
    import hashlib
    ts = core.now()
    idempotency_key = hashlib.sha256(f"{business_id}:{ts}:send".encode()).hexdigest()[:32]

    # Record in outreach send ledger (review-only transport still blocks actual send)
    # This records the INTENT to send; actual transport dispatch is separate
    d.execute("""
        CREATE TABLE IF NOT EXISTS outreach_send_ledger(
            id INTEGER PRIMARY KEY,
            business_id INTEGER NOT NULL,
            transport TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('pending','sent','failed')),
            provider_message_id TEXT,
            idempotency_key TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            sent_at TEXT
        )
    """)

    d.execute("""
        INSERT INTO outreach_send_ledger(business_id, transport, status, idempotency_key, created_at)
        VALUES(?,?,?,?,?)
    """, (business_id, 'review', 'pending', idempotency_key, core.now()))

    return {
        "business_id": business_id,
        "status": "REVIEW_ONLY",
        "idempotency_key": idempotency_key,
        "note": "Send recorded in ledger; actual dispatch blocked by review-only transport. Enable live transport to send.",
        "ledger_recorded": True,
        "transport": "review",
    }
