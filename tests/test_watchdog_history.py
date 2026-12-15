from unittest.mock import MagicMock

import pytest

from auditor_toolkit.monitoring.watchdog import Watchdog


def test_consecutive_snapshots_compare_to_latest(tmp_path, monkeypatch):
    monkeypatch.delenv("ALERT_WEBHOOK_URL", raising=False)
    watch = Watchdog(output_root=tmp_path)
    assert watch.run_check("example.org", [{"issue": "old"}])["first_audit"]
    result = watch.run_check("example.org", [{"defect_key": "new"}])
    assert result["regressions"] == ["new"]
    assert result["resolved"] == ["old"]
    assert result["alert"]["status"] == "skipped"
    assert not watch.run_check("example.org", [{"issue": "new"}])["regressions"]
    assert watch.take_snapshot("../other", []).parent == tmp_path / "snapshots"


@pytest.mark.parametrize("url", ["file:///tmp/a", "https://127.0.0.1/", "https://localhost/"])
def test_reject_private_webhooks(url, tmp_path, monkeypatch):
    send = MagicMock()
    monkeypatch.setattr("urllib.request.urlopen", send)
    watch = Watchdog(snapshot_dir=tmp_path, webhook_url=url)
    assert watch.send_alert("example.org", ["broken"])["status"] == "failed"
    send.assert_not_called()


def test_alert_delivery_and_failure(tmp_path, monkeypatch):
    send = MagicMock()
    send.return_value.__enter__.return_value.status = 202
    monkeypatch.setattr("urllib.request.urlopen", send)
    monkeypatch.setattr("socket.getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("8.8.8.8", 443))])
    watch = Watchdog(snapshot_dir=tmp_path, webhook_url="https://example.org/hook")
    assert watch.send_alert("example.org", ["broken"]) == {"status": "sent", "code": 202}
    assert b"broken" in send.call_args.args[0].data
    send.side_effect = OSError("offline")
    assert watch.send_alert("example.org", ["broken"])["status"] == "failed"
