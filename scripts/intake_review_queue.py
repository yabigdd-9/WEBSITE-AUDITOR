"""Separate unreviewed search results from authorized prospects and audit jobs."""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scripts.cloud_discovery import canonical_domain
from scripts.hosted_intake import MARKETS, TRADES
from scripts.report_vault import write_encrypted

CAPACITY = 250


def shortlist(state, packet, now):
    """Keep a bounded 30-day review queue. Never grant audit permission."""
    market = packet.get("market", "canterbury")
    if market not in MARKETS:
        raise ValueError("Unexpected intake market")
    locations, _, suffix, queue = MARKETS[market]
    queries = {f"{trade} {town}" for trade in TRADES for town in locations}
    if state.get("storage_authority") != "postgres" or not state.get("checkpoint_import"):
        raise ValueError("Unverified storage authority")
    if not 1 <= len(packet["candidates"]) <= 50:
        raise ValueError("Unexpected intake size")
    known = {canonical_domain(p["domain"]) for collection in ("prospects", "discovery_candidates")
             for p in state.get(collection, {}).values()}
    cutoff = (now - timedelta(days=30)).isoformat()
    pending = {k: v for k, v in state.get(queue, {}).items()
               if k not in known and v["last_seen"] >= cutoff}
    counts = dict(new=0, repeated=0, already_known=0, overflow=0)
    for item in packet["candidates"]:
        host = canonical_domain(item["domain"])
        if (not host.endswith(suffix) or host == suffix[1:] or host != item["domain"]
                or item["query"] not in queries or item["audit_authorized"] is not False):
            raise ValueError("Unexpected review candidate")
        if host in known:
            counts["already_known"] += 1
        elif host in pending:
            pending[host] = dict(pending[host], last_seen=now.isoformat())
            counts["repeated"] += 1
        elif len(pending) >= CAPACITY:
            counts["overflow"] += 1
        else:
            counts["new"] += 1
            pending[host] = dict(domain=host, query=item["query"], source_lane="searxng",
                                 source_url="https://" + host + "/", audit_authorized=False,
                                 status="pending_policy_review", first_seen=now.isoformat(),
                                 last_seen=now.isoformat())
    state[queue] = pending
    return counts


def main():
    from scripts.cloud_prospect_pipeline import MAX_STATE_BYTES
    from scripts.postgres_store import PostgresPipelineStore

    root = Path(os.environ["RUNNER_TEMP"])
    source = root / "pending-review.json"
    stage = "reading staged packet"
    try:
        packet = json.loads(source.read_text(encoding="utf-8"))
        now = datetime.now(timezone.utc)
        market = os.environ.get("WA_INTAKE_MARKET", "canterbury")
        if packet.get("market", "canterbury") != market:
            raise ValueError("Intake market mismatch")
        queue = MARKETS[market][3]
        stage = "opening verified database transaction"
        with PostgresPipelineStore().transaction() as state:
            stage = "checking review eligibility"
            counts = shortlist(state, packet, now)
            if len(json.dumps(state).encode()) > MAX_STATE_BYTES - 100_000:
                raise ValueError("Insufficient checkpoint headroom")
            rows = sorted(state[queue].values(), key=lambda row: row["first_seen"])
            stage = "encrypting review packet"
            write_encrypted({"created_at": now.isoformat(), "market": market, "candidates": rows},
                            os.environ["MM_REPORT_PUBLIC_KEY_B64"], root / "review-queue.enc")
            stage = "committing database transaction"
        print(json.dumps(dict(counts, pending=len(rows)), sort_keys=True))
        if counts["overflow"]:
            print("::warning::Review queue full. Excess candidates remain in the daily packet.")
    except Exception:
        raise SystemExit(f"Review queue update failed while {stage}") from None
    finally:
        source.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
