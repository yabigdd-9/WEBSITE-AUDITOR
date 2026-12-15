import json
from types import SimpleNamespace

import pytest

from auditor_toolkit import actions, network

URL = "https://example.org/"


def test_import_and_preview(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "input.json"
    item = {
        "defect_key": "missing_title",
        "defect": "title",
        "source_url": URL,
        "finding_id": "title",
    }
    report = {"schema_version": 2, "url": URL, "run_id": "test", "defects": [item, item]}
    for invalid in ([], {"defects": []}, {**report, "run_id": ""}, {**report, "defects": [{}]}):
        path.write_text(json.dumps(invalid))
        with pytest.raises(ValueError):
            actions.import_report(path)
    path.write_text(json.dumps(report))
    data = actions.import_report(path)
    out = tmp_path / "out"
    for _ in range(2):
        assert actions.preview_report(data, out)["count"] == 1
    assert len(json.loads((out / "events.json").read_text())) == 1
    assert "CMS" in (out / "title.md").read_text()
    for status in ("blocked", "cancelled"):
        if status == "cancelled":
            (out / "CANCELLED").touch()
        actions.preview_report(data, out, {"enabled": False})
        payload = json.loads((out / "preview.json").read_text())
        assert payload["items"][0]["status"] == status
        assert payload["external_dispatch"] is False
    with pytest.raises(ValueError):
        actions.artifact_id("../test")


def test_certificate_monitor_summary(monkeypatch):
    from datetime import UTC, datetime, timedelta
    from unittest.mock import MagicMock

    socket = MagicMock()
    context = MagicMock()
    monkeypatch.setattr(network.socket, "create_connection", socket)
    monkeypatch.setattr(network.ssl, "create_default_context", lambda: context)
    conn = context.wrap_socket.return_value.__enter__.return_value
    conn.version.return_value = "TLSv1.3"
    conn.cipher.return_value = ("fixture",)
    conn.getpeercert.side_effect = [
        {
            "notAfter": (datetime.now(UTC) + timedelta(days=days)).strftime(
                "%b %d %H:%M:%S %Y GMT"
            ),
            "subjectAltName": [("DNS", "example.org"), ("IP Address", "127.0.0.1")],
        }
        for days in (-2, 10, 90)
    ]
    urls = [URL + name for name in ("expired", "soon", "ok")] + ["http://example.org"]
    result = network.monitor_certificates(urls)
    assert result["critical"] == [urls[0], urls[3]]
    assert result["expiring_soon"] == [urls[1]]
    assert result["ok"] == [urls[2]]
    assert result["details"][urls[2]]["san"] == ["example.org"]
    assert socket.call_count == 3


@pytest.mark.parametrize("fail", [True, False])
def test_optional_stage_results(monkeypatch, fail):
    from unittest.mock import Mock

    from auditor_toolkit import pipeline_stages as stages

    ctx = SimpleNamespace(
        checks={"fetch": {"status": "ok"}},
        timestamp="now",
        final_url=URL,
        opts=SimpleNamespace(external_tools=True, tls=True, timeout=5),
        findings=[],
        evidence={},
    )
    for name in ("run_lychee", "run_lighthouse", "inspect_tls"):
        monkeypatch.setattr(
            stages,
            name,
            Mock(side_effect=RuntimeError("offline") if fail else None, return_value=([name], {})),
        )
    stages.ExternalToolsStage().execute(ctx)
    stages.TLSSStage().execute(ctx)
    for key in ("lychee", "lighthouse", "tls"):
        assert ctx.checks[key]["required"]
        if fail:
            assert ctx.checks[key]["reason"] == "offline"
        else:
            assert ctx.evidence[key]["observed_at"] == "now"
    assert len(ctx.findings) == (0 if fail else 3)
