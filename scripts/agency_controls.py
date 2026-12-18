"""Internal recommendations only. No transport, invoicing or deployment."""

from datetime import timedelta
from zoneinfo import ZoneInfo

STOP = {"reply", "decline", "opt_out", "complaint", "bounce", "suppressed"}
ESCALATE = {"refund", "dispute", "scope_change", "security", "serious_failure"}
ZONES = {
    "NZ": {"Pacific/Auckland", "Pacific/Chatham"},
    "AU": {
        "Australia/" + city
        for city in ("Sydney", "Brisbane", "Perth", "Adelaide", "Melbourne", "Hobart", "Darwin")
    },
}


def followup(*, now, country, zone, holidays, history, signals, checks):
    """Use provider-accepted timestamps only. Recheck eligibility for every draft."""
    if country not in ZONES or zone not in ZONES[country] or now.tzinfo is None:
        return "unknown_local_time"
    if signals is None or set(signals) & STOP or set(signals) & ESCALATE:
        return "stop"
    if signals:
        return "review_unknown_signal"
    if not history or len(history) >= 3:
        return "no_followup"
    if any(
        checks.get(k) is not True
        for k in (
            "consent_current",
            "sender_verified",
            "unsubscribe_tested",
            "calendar_verified",
            "inbox_reconciled",
            "sent_reconciled",
            "no_pending_attempt",
            "suppression_checked",
            "evidence_verified",
            "concept_verified",
            "provider_capacity",
            "zero_spend",
            "proofread",
            "independent_judge",
            "legal_review",
            "local_business_hours",
        )
    ):
        return "blocked"
    if (
        holidays is None
        or any(t.tzinfo is None for t in history)
        or history != sorted(set(history))
    ):
        return "invalid_history"
    tz = ZoneInfo(zone)
    local = now.astimezone(tz)
    due = history[-1].astimezone(tz).date()

    def working(day):
        return day.weekday() < 5 and day not in holidays

    remaining = 4 if len(history) == 1 else 7
    for _ in range(60):
        due += timedelta(days=1)
        if working(due):
            remaining -= 1
        if not remaining:
            break
    if remaining or local.date() < due or not working(local.date()) or not 9 <= local.hour < 17:
        return "wait"
    return "draft_only"


def recommendation(event):
    if event in ESCALATE:
        return "escalate_owner"
    if event in {"opt_out", "bounce", "decline", "complaint", "suppressed"}:
        return "stop_contact"
    if event in {"progress", "revision", "reply", "enquiry"}:
        return "pause_sequence_review_reply"
    return "manual_review"


def quote(*, country, kind, price, floor, cost, comparables, approvals):
    if country not in ZONES or kind not in {"audit", "implementation"}:
        raise ValueError("Unknown market or service")
    currency = "NZD" if country == "NZ" else "AUD"
    if any(
        approvals.get(k) is not True
        for k in (
            "floor",
            "scope",
            "terms",
            "tax",
            "identity",
            "payment_method",
            "capacity",
            "local_comparables",
        )
    ):
        raise ValueError("Unverified commercial terms")
    if (
        any(type(v) is not int or v < 0 for v in (price, floor, cost))
        or price < floor
        or floor <= cost
    ):
        raise ValueError("Unprofitable or unapproved amount")
    if (
        len(
            {
                row["source"]
                for row in comparables
                if row.get("currency") == currency
                and row.get("verified") is True
                and row.get("source")
                and type(row.get("minor")) is int
                and row["minor"] > 0
            }
        )
        < 2
    ):
        raise ValueError("Insufficient distinct market evidence")
    if kind == "implementation" and price % 2:
        raise ValueError("Choose a price divisible into equal instalments")
    upfront = price if kind == "audit" else price // 2
    return dict(
        currency=currency,
        kind=kind,
        upfront=upfront,
        balance=price - upfront,
        invoice_enabled=False,
    )


def delivery(plan, checks, receipts):
    if checks.get("accepted") is not True:
        return "await_acceptance"
    seen = set()
    paid = 0
    for r in receipts:
        if (
            not r.get("id")
            or r["id"] in seen
            or r.get("currency") != plan["currency"]
            or not checks.get("invoice_id")
            or r.get("invoice_id") != checks["invoice_id"]
            or r.get("cleared") is not True
            or type(r.get("minor")) is not int
            or r["minor"] <= 0
        ):
            return "reconcile"
        seen.add(r["id"])
        paid += r["minor"]
    if paid > plan["upfront"] + plan["balance"]:
        return "reconcile"
    if paid < plan["upfront"]:
        return "await_funds"
    if plan["kind"] == "audit":
        return "audit_review"
    for key in (
        "customer_permission",
        "scoped_access",
        "staging",
        "independent_qa",
        "demonstration",
        "customer_approval",
        "backup",
        "rollback_test",
    ):
        if checks.get(key) is not True:
            return "await_" + key
    if paid < plan["upfront"] + plan["balance"]:
        return "await_balance"
    return "release_review_only"
