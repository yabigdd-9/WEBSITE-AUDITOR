from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from scripts.agency_controls import ESCALATE, STOP, delivery, followup, quote, recommendation


def test_sequence():
    zone = "Pacific/Auckland"

    def day(d):
        return datetime(2026, 12, d, 10, tzinfo=ZoneInfo(zone))

    checks = dict.fromkeys(
        "consent_current sender_verified unsubscribe_tested calendar_verified inbox_reconciled sent_reconciled no_pending_attempt suppression_checked evidence_verified concept_verified provider_capacity zero_spend proofread independent_judge legal_review local_business_hours".split(),
        True,
    )
    args = dict(
        now=day(7),
        history=[day(1)],
        country="NZ",
        zone=zone,
        holidays=set(),
        signals=[],
        checks=checks,
    )
    assert followup(**args) == "draft_only"
    for key in checks:
        assert followup(**dict(args, checks=dict(checks, **{key: False}))) == "blocked"
    for signal in STOP | ESCALATE:
        assert followup(**dict(args, signals=[signal])) == "stop"
    assert followup(**dict(args, holidays={day(2).date()})) == "wait"
    args.update(now=day(15), history=[day(1), day(7)])
    assert followup(**args) == "wait"
    args.update(now=day(16))
    assert followup(**args) == "draft_only"
    args["history"].append(day(16))
    assert followup(**args) == "no_followup"
    assert recommendation("refund") == "escalate_owner"
    assert recommendation("reply") == "pause_sequence_review_reply"


@pytest.mark.parametrize("market,code", [("AU", "AUD"), ("NZ", "NZD")])
def test_fixture_delivery(market, code):
    args = dict(
        country=market,
        kind="implementation",
        price=20000,
        floor=18000,
        cost=9000,
        comparables=[
            dict(currency=code, verified=True, source=s, minor=19000)
            for s in ("fixture1", "fixture2")
        ],
        approvals=dict.fromkeys(
            "floor scope terms tax identity payment_method capacity local_comparables".split(), True
        ),
    )
    with pytest.raises(ValueError):
        quote(**dict(args, price=17999))
    with pytest.raises(ValueError):
        quote(**dict(args, approvals={}))
    assert quote(**dict(args, kind="audit"))["upfront"] == 20000
    plan = quote(**args)
    assert not plan["invoice_enabled"] and plan["upfront"] == plan["balance"] == 10000
    checks = {"invoice_id": "fixture"}
    payment = dict(invoice_id="fixture", currency=code, cleared=True, minor=10000, id="test1")
    assert delivery(plan, checks, []) == "await_acceptance"
    checks.update(accepted=True)
    assert delivery(plan, checks, []) == "await_funds"
    assert delivery(plan, checks, [payment, payment]) == "reconcile"
    assert delivery(plan, checks, [dict(payment, cleared=False)]) == "reconcile"
    for key in "customer_permission scoped_access staging independent_qa demonstration customer_approval backup rollback_test".split():
        assert delivery(plan, checks, [payment]) == "await_" + key
        checks[key] = True
    assert delivery(plan, checks, [payment]) == "await_balance"
    assert delivery(plan, checks, [payment, dict(payment, id="test2")]) == "release_review_only"
