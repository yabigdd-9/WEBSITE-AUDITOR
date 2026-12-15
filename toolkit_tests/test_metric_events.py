from types import SimpleNamespace

import pytest

from auditor_toolkit import metrics as m


def test_context_exports_events_and_cleans_up_on_error():
    with pytest.raises(RuntimeError, match="interrupted"):
        with m.audit_metrics_context("sample", "https://example.org", "events-test") as ctx:
            assert m.get_current_context() is ctx
            ctx.record_check_start("example")
            ctx.record_check_complete("example", "ok", [{"severity": "low", "check": "event-test"}])
            assert not ctx.check_timers
            ctx.record_http_request("GET", "metrics.example", 201, 0.1, 35)
            ctx.record_cache_hit("event-cache")
            ctx.record_cache_miss("event-cache")
            ctx.record_rate_limit_delay("metrics.example", 0.5)
            ctx.record_external_api("events-api", "ok", 0.01)
            ctx.record_error("test-timeout", "fetch")
            ctx.record_audit_complete("partial", 91, 1)
            raise RuntimeError("interrupted")
    assert m.get_current_context() is None
    report = m.generate_latest().decode()
    for label in (
        "events-test",
        "event-test",
        "metrics.example",
        "event-cache",
        "events-api",
        "test-timeout",
    ):
        assert label in report


def test_batch_duration_units(monkeypatch):
    from unittest.mock import Mock

    histogram = Mock()
    monkeypatch.setattr(m, "audit_check_duration_seconds", histogram)
    m.record_audit_metrics(
        "id",
        "https://example.org",
        "sample",
        "ok",
        80,
        [{}],
        {"dns": {"status": "ok", "elapsed_ms": 250}},
        1000,
    )
    histogram.labels.assert_called_once_with(check_name="dns", status="ok")
    histogram.labels.return_value.observe.assert_called_once_with(0.25)


def test_middleware_passes_through_response():
    request = SimpleNamespace(method="GET", url=SimpleNamespace(hostname=None))
    response = SimpleNamespace(status_code=404)
    assert m.metrics_middleware(request, lambda req: response) is response


def test_metrics_endpoint_survives_unavailable_system_stats(monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    def unavailable():
        raise OSError("unavailable")

    with TestClient(m.create_metrics_app()) as client:
        assert client.get("/health").json()["status"] == "healthy"
        assert client.get("/metrics").status_code == 200
        monkeypatch.setattr(m, "record_system_metrics", unavailable)
        assert "# HELP" in client.get("/metrics").text
