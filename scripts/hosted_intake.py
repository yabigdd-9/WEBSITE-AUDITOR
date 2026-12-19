"""Collect a bounded review packet. No queue writes or outbound contact."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from scripts.cloud_discovery import canonical_domain, existing_adapter
from scripts.report_vault import write_encrypted

TRADES = ("plumber", "electrician", "builder")
LOCATIONS = ("christchurch", "timaru", "rangiora", "ashburton", "rolleston")
AU_LOCATIONS = ("sydney", "melbourne", "brisbane", "perth", "adelaide", "darwin", "hobart", "canberra", "goondiwindi")
MARKETS = {
    "canterbury": (LOCATIONS, "Canterbury", ".co.nz", "pending_search_review"),
    "australia": (AU_LOCATIONS, "Australia", ".com.au", "pending_australia_search_review"),
}


def collect(search, now, market="canterbury"):
    locations, region, suffix, _ = MARKETS[market]
    location = locations[now.toordinal() % len(locations)]
    unique = {}
    for trade in TRADES:
        query = f"{trade} {location}"
        for row in search(query, region, limit=25):
            try:
                host = canonical_domain(row["public_website"])
            except (KeyError, TypeError, ValueError):
                continue
            if host.endswith(suffix) and host != suffix[1:]:
                unique.setdefault(host, {
                    "domain": host, "source_url": row["public_website"],
                    "query": query, "source_lane": "searxng",
                    "status": "pending_policy_review", "audit_authorized": False,
                })
    if not unique:
        raise RuntimeError("No candidate domains returned by hosted search")
    return {"created_at": now.isoformat(), "market": market, "candidates": list(unique.values())[:50]}


def main():
    key = os.environ["MM_REPORT_PUBLIC_KEY_B64"]
    if not key:
        raise RuntimeError("Missing report encryption configuration")
    market = os.environ.get("WA_INTAKE_MARKET", "canterbury")
    document = collect(existing_adapter().searxng_candidates, datetime.now(timezone.utc), market)
    write_encrypted(document, key, Path(os.environ["RUNNER_TEMP"]) / "intake.enc")
    if os.environ.get("WA_STAGE_REVIEW") == "true":
        path = Path(os.environ["RUNNER_TEMP"]) / "pending-review.json"
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
            json.dump(document, out)
    print(f"Encrypted {len(document['candidates'])} candidates for review. Zero sends.")


if __name__ == "__main__":
    main()
