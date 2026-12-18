"""Read-only seven-day coverage of completed schedule windows on master."""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scripts.check_durable_schedule_health import REPO_PATTERN, created_utc, github_json

# Workflow, UTC anchor, recurrence in hours. Exclude the current open window.
SCHEDULES = (
    ("cloud-prospect-pipeline.yml", 4, 50, 6),
    ("cloud-scheduled-audits.yml", 2, 20, 12),
    ("hosted-intake.yml", 1, 31, 24),
)


def coverage(now, runs, hour, minute, hours):
    if now.tzinfo is None:
        raise ValueError("Timezone required")
    now = now.astimezone(timezone.utc)
    anchor = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    interval = timedelta(hours=hours)
    end = anchor + ((now - anchor) // interval) * interval
    start = end - timedelta(days=7)
    slots = {}
    for run in runs:
        if run.get("event") != "schedule" or run.get("head_branch") != "master":
            continue
        created = created_utc(run)
        if start <= created < end:
            index = (created - start) // interval
            slots.setdefault(index, []).append(run.get("conclusion"))
    passed = sum(values == ["success"] for values in slots.values())
    return passed, 168 // hours, end


def main():
    repo = os.environ["GITHUB_REPOSITORY"]
    if not REPO_PATTERN.fullmatch(repo):
        raise ValueError("Invalid repository")
    now = datetime.now(timezone.utc)
    lines = ["## Scheduled workflow coverage over seven days", "",
             "| Workflow | Successful windows | Through UTC |", "|---|---:|---|"]
    for name, hour, minute, hours in SCHEDULES:
        response = github_json(f"repos/{repo}/actions/workflows/{name}/runs"
                               "?branch=master&event=schedule&per_page=100")
        passed, expected, end = coverage(now, response["workflow_runs"], hour, minute, hours)
        lines.append(f"| {name} | {passed}/{expected} | {end.isoformat()} |")
    lines.extend(["", "Each closed window requires exactly one successful scheduled run. "
                  "Manual runs and pushes do not count. This measures workflow coverage, "
                  "not individual site completion. Pre-launch gaps remain visible for seven days."])
    report = "\n".join(lines) + "\n"
    print(report)
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as out:
        out.write(report)


if __name__ == "__main__":
    main()
