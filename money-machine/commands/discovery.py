"""Discovery commands for mm_operator."""

from __future__ import annotations

import argparse
import contextlib
import json
from datetime import datetime
from pathlib import Path


def register(subparsers: argparse._SubParsersAction):
    """Register discovery commands."""
    p = subparsers.add_parser("discover-import")
    p.add_argument("--file", required=True)
    p.add_argument("--region", default="")
    p.add_argument("--source", default="import")
    p.add_argument("--dry-run", action="store_true")

    p = subparsers.add_parser("discover-search")
    p.add_argument("--query", required=True)
    p.add_argument("--region", required=True)
    p.add_argument("--endpoint", default="http://127.0.0.1:8888")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--dry-run", action="store_true")

    p = subparsers.add_parser("discover-campaign")
    p.add_argument("--campaign", required=True, help="Campaign ID from config/discovery_campaigns.yaml")
    p.add_argument("--endpoint", default="http://127.0.0.1:8888")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--output", help="Optional JSON output file for campaign run summary")


def handle(a: argparse.Namespace) -> dict:
    """Handle discovery commands."""
    import mm_discovery
    from mm_core import connect, root

    r = root()
    if not r.exists():
        raise ValueError(f"MM_ROOT directory does not exist: {r}")

    if a.cmd == "discover-import":
        candidates, rejected = mm_discovery.read_candidates(a.file, a.region, a.source)
        with contextlib.closing(connect(r / "database" / "money_machine.db")) as d, d:
            result = mm_discovery.ingest(d, candidates, actor="mm-" + a.cmd, dry_run=a.dry_run)
        result["source_rejections"] = rejected
        result["external_sends"] = 0
        return result

    if a.cmd == "discover-search":
        try:
            candidates = mm_discovery.searxng_candidates(a.query, a.region, a.endpoint, a.limit)
        except mm_discovery.SearchBlocked as e:
            return {
                "query": a.query,
                "region": a.region,
                "dry_run": a.dry_run,
                "candidates": [],
                "blocked": {"code": e.code, "endpoint": e.endpoint, "detail": e.detail},
                "note": "Search lane is blocked in this environment; run on a host with a local SearXNG for ranked candidates.",
            }
        rejected = []
        with contextlib.closing(connect(r / "database" / "money_machine.db")) as d, d:
            result = mm_discovery.ingest(d, candidates, actor="mm-" + a.cmd, dry_run=a.dry_run)
        result["source_rejections"] = rejected
        result["external_sends"] = 0
        return result

    if a.cmd == "discover-campaign":
        return _handle_discover_campaign(a, r)

    return {"error": f"unknown discovery command: {a.cmd}"}


def _handle_discover_campaign(a: argparse.Namespace, r: Path) -> dict:
    """Run a discovery campaign from config."""
    import mm_discovery

    # Load campaign configuration
    config_path = r / "config" / "discovery_campaigns.yaml"
    if not config_path.exists():
        raise ValueError(f"Campaign config not found: {config_path}")

    import yaml
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    campaigns = config.get("campaigns", {})
    campaign = campaigns.get(a.campaign)
    if not campaign:
        available = list(campaigns.keys())
        raise ValueError(f"Campaign '{a.campaign}' not found. Available: {available}")

    if not campaign.get("enabled", True):
        raise ValueError(f"Campaign '{a.campaign}' is disabled")

    # Prepare campaign run summary
    run_summary = {
        "campaign_id": a.campaign,
        "name": campaign.get("name", a.campaign),
        "region": campaign.get("region", ""),
        "timestamp": datetime.utcnow().isoformat() + "Z",
        "endpoint": a.endpoint,
        "dry_run": a.dry_run,
        "queries": campaign.get("queries", []),
        "max_results_per_query": campaign.get("max_results_per_query", 30),
        "query_results": [],
        "total_candidates": 0,
        "ingest_summary": None,
    }

    all_candidates = []
    seen_hosts = set()

    # Execute each query in the campaign
    for query in campaign.get("queries", []):
        try:
            candidates = mm_discovery.searxng_candidates(
                query, campaign["region"], a.endpoint, campaign.get("max_results_per_query", 30)
            )
            # Deduplicate across queries in this campaign
            unique_candidates = []
            for c in candidates:
                if c["canonical_host"] not in seen_hosts:
                    seen_hosts.add(c["canonical_host"])
                    unique_candidates.append(c)
            all_candidates.extend(unique_candidates)
            run_summary["query_results"].append({
                "query": query,
                "candidates_found": len(candidates),
                "unique_added": len(unique_candidates),
            })
        except mm_discovery.SearchBlocked as e:
            run_summary["query_results"].append({
                "query": query,
                "blocked": {"code": e.code, "endpoint": e.endpoint, "detail": e.detail},
            })
        except Exception as e:
            run_summary["query_results"].append({
                "query": query,
                "error": str(e)[:200],
            })

    run_summary["total_candidates"] = len(all_candidates)

    # Ingest candidates
    if all_candidates:
        with contextlib.closing(connect(r / "database" / "money_machine.db")) as d, d:
            ingest_result = mm_discovery.ingest(d, all_candidates, actor=f"mm-discover-campaign:{a.campaign}", dry_run=a.dry_run)
        run_summary["ingest_summary"] = ingest_result

    # Persist campaign run summary
    if not a.dry_run:
        _persist_campaign_run(r, run_summary)

    # Write output file if requested
    if a.output:
        output_path = Path(a.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(run_summary, indent=2, sort_keys=True))

    run_summary["external_sends"] = 0
    return run_summary


def _persist_campaign_run(r: Path, run_summary: dict):
    """Persist campaign run to state/discovery-campaigns/."""
    campaigns_dir = r / "state" / "discovery-campaigns"
    campaigns_dir.mkdir(parents=True, exist_ok=True)

    # JSONL file per campaign
    campaign_file = campaigns_dir / f"{run_summary['campaign_id']}.jsonl"
    with campaign_file.open("a", encoding="utf-8") as f:
        f.write(json.dumps(run_summary, sort_keys=True) + "\n")

    # Also write a summary index
    index_file = campaigns_dir / "index.json"
    index = []
    if index_file.exists():
        try:
            index = json.loads(index_file.read_text(encoding="utf-8"))
        except Exception:
            index = []

    # Keep only last 100 entries in index
    index_entry = {
        "campaign_id": run_summary["campaign_id"],
        "timestamp": run_summary["timestamp"],
        "total_candidates": run_summary["total_candidates"],
        "ingested": run_summary.get("ingest_summary", {}).get("counts", {}).get("inserted", 0),
        "duplicates": run_summary.get("ingest_summary", {}).get("counts", {}).get("duplicates", 0),
    }
    index.append(index_entry)
    index = index[-100:]
    index_file.write_text(json.dumps(index, indent=2, sort_keys=True))