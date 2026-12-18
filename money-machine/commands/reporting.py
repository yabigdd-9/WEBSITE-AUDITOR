"""Reporting commands for mm_operator."""

from __future__ import annotations

import argparse
import json

import mm_core as core


def register(subparsers: argparse._SubParsersAction):
    """Register reporting commands."""
    p = subparsers.add_parser("report")
    p.add_argument("granularity", nargs="?", choices=["daily"], default="daily")

    for cmd in ("alerts", "rotate-logs"):
        subparsers.add_parser(cmd)


def _pilot_status(d, format_type='json'):
    """Show all prospects in pilot cycle with gate status."""
    # Get all prospects in pilot-relevant states
    pilot_states = ('DEMO_READY', 'APPROVAL_PENDING', 'APPROVED_TO_SEND', 'READY_TO_SEND', 'SENT', 'RESPONDED')
    placeholders = ','.join('?' * len(pilot_states))
    rows = d.execute(
        f"SELECT pi.*, b.name, b.public_website, b.region FROM pipeline_items pi "
        f"JOIN businesses b ON pi.business_id = b.id "
        f"WHERE pi.state IN ({placeholders}) ORDER BY pi.updated_at ASC",
        pilot_states
    ).fetchall()

    prospects = []
    for r in rows:
        payload = json.loads(r['payload'] or '{}')
        # Check approval status
        import mm_approval as appr
        appr.migrate(d)
        approval_status = appr.evaluate(d, r['business_id'])

        # Check consent evidence
        consent = d.execute(
            "SELECT * FROM mm_contact_evidence WHERE business_id=? AND contact_permission_basis IS NOT NULL",
            (r['business_id'],)
        ).fetchone()

        # Check transport config
        transport = d.execute(
            "SELECT * FROM mm_transport_config WHERE business_id=?", (r['business_id'],)
        ).fetchone()

        prospects.append({
            'business_id': r['business_id'],
            'name': r['name'],
            'public_website': r['public_website'],
            'region': r['region'],
            'state': r['state'],
            'tier': json.loads(r['payload'] or '{}').get('tier', 'UNKNOWN'),
            'commercial_score': json.loads(r['payload'] or '{}').get('commercial_score', 0),
            'technical_score': json.loads(r['payload'] or '{}').get('technical_score', 0),
            'approval_gates': approval_status.get('gates', {}) if approval_status else {},
            'consent_recorded': consent is not None,
            'transport_enabled': transport is not None,
            'approval_ready': approval_status.get('all_passed', False) if approval_status else False,
        })

    return {
        'generated_at': core.now(),
        'total_in_pilot': len(prospects),
        'prospects': prospects,
    }


def handle(a: argparse.Namespace) -> dict:
    """Handle reporting commands."""
    import mm_reporting

    if a.cmd == "report":
        result = mm_reporting.daily_report()
        return {k: result[k] for k in ("report", "delta", "safety_attestation")}
    elif a.cmd == "alerts":
        return mm_reporting.evaluate_alerts()
    elif a.cmd == "rotate-logs":
        result = [r for r in (mm_reporting.rotate_jsonl("metrics.jsonl"), mm_reporting.rotate_jsonl("errors.jsonl")) if r]
        return {"rotated": result}
    else:
        raise ValueError(f"Unknown reporting command: {a.cmd}")