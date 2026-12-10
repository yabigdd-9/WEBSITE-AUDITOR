import json
from pathlib import Path
from subprocess import CompletedProcess

import pytest

import nightly_watchdog


@pytest.mark.parametrize("status", ["partial", "failed", "complete"])
def test_nightly_uses_only_the_current_complete_audit(tmp_path, monkeypatch, capsys, status):
    monkeypatch.chdir(tmp_path)
    Path("clients.txt").write_text("https://example.com\n")
    snapshots = Path("outputs/snapshots")
    snapshots.mkdir(parents=True)
    previous = snapshots / "example.com_20200101_000000.json"
    previous.write_text(json.dumps({"defect_keys": ["previous"], "count": 1}))

    def audit(command, **kwargs):
        if "--output" in command:
            report = {"status": status, "defects": [{"finding_id": "current"}]}
            Path(command[command.index("--output") + 1]).write_text(json.dumps(report))
        return CompletedProcess(command, 1 if status == "failed" else 0)

    monkeypatch.setattr(nightly_watchdog.subprocess, "run", audit)
    monkeypatch.setenv("ALERT_WEBHOOK_URL", "https://example.invalid/webhook")
    monkeypatch.setattr(
        "website_auditor.monitoring.watchdog.Watchdog.send_alert",
        lambda *args: pytest.fail("Nightly watchdog attempted external sending"),
    )

    result = nightly_watchdog.run_nightly()

    if status == "complete":
        assert result == 0
        alerts = json.loads(Path("outputs/nightly_alerts.json").read_text())
        assert alerts == [{"domain": "example.com", "regressions": ["current"]}]
        assert len(list(snapshots.iterdir())) == 2
    else:
        assert result == 1
        assert list(snapshots.iterdir()) == [previous]
        assert "stable" not in capsys.readouterr().out
