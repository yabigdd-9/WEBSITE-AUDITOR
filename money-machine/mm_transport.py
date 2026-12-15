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
