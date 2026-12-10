#!/usr/bin/env python3
"""Compare complete client audits with the last saved watchdog snapshots."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from website_auditor.monitoring.watchdog import Watchdog


def run_nightly():
    clients_file = Path("clients.txt")
    if not clients_file.is_file():
        print("Nightly watchdog blocked: clients.txt is missing.")
        return 1

    domains = [line.strip() for line in clients_file.read_text().splitlines() if line.strip()]
    if not domains:
        print("Nightly watchdog blocked: no clients configured.")
        return 1

    watchdog = Watchdog()
    failures = 0
    alerts = []
    with tempfile.TemporaryDirectory(prefix="wa-nightly-") as directory:
        for index, url in enumerate(domains):
            audit_path = Path(directory) / f"audit-{index}.json"
            try:
                domain = urlsplit(url if "://" in url else f"https://{url}").hostname
                if not domain:
                    raise ValueError("Missing audit hostname")
                result = subprocess.run(
                    [
                        sys.executable,
                        "website_auditor.py",
                        url,
                        "--format",
                        "json",
                        "--output",
                        str(audit_path),
                    ],
                    capture_output=True,
                    check=False,
                )
                if result.returncode:
                    raise ValueError("Audit subprocess failed")
                report = json.loads(audit_path.read_text())
                if report["status"] != "complete" or not isinstance(report["defects"], list):
                    raise ValueError("Audit report is incomplete")
                defects = [{"defect_key": item["finding_id"]} for item in report["defects"]]
                if any(
                    not isinstance(item["defect_key"], str) or not item["defect_key"]
                    for item in defects
                ):
                    raise ValueError("Audit report has invalid finding IDs")
                comparison = watchdog.detect_regressions(domain, defects)
                watchdog.take_snapshot(domain, defects)
            except (OSError, ValueError, TypeError, KeyError):
                failures += 1
                continue

            if comparison["regressions"]:
                alerts.append({"domain": domain, "regressions": sorted(comparison["regressions"])})

    alert_path = Path("outputs/nightly_alerts.json")
    if alerts:
        alert_path.write_text(json.dumps(alerts, indent=2))
    elif not failures:
        alert_path.unlink(missing_ok=True)
    print(
        f"Nightly watchdog: {len(domains) - failures} complete, {failures} failed, "
        f"{len(alerts)} with regressions."
    )
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(run_nightly())
