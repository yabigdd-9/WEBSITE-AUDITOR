import json
import logging
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest

from auditor_toolkit import logging_config as logs
from auditor_toolkit.runtime import health


@pytest.mark.parametrize("usage,expected", [(30, "HEALTHY"), (75, "DEGRADED"), (90, "UNHEALTHY")])
def test_memory_thresholds(monkeypatch, usage, expected):
    memory = SimpleNamespace(total=2**32, available=2**30, percent=usage)
    monkeypatch.setitem(sys.modules, "psutil", SimpleNamespace(virtual_memory=lambda: memory))
    result = health.check_memory()
    assert result.status.name == expected
    assert result.details["total_gb"] == 4


@pytest.mark.parametrize("code,expected", [(200, "HEALTHY"), (429, "DEGRADED"), (503, "UNHEALTHY")])
def test_api_health_aggregation(monkeypatch, code, expected):
    factory = MagicMock()
    monkeypatch.setattr(httpx, "Client", factory)
    client = factory.return_value.__enter__.return_value
    client.get.return_value.status_code = 403
    client.post.return_value.status_code = code
    result = health.check_external_apis(check_pollinations=False)
    assert result.status.name == expected
    assert result.details["apis"]["pagespeed"]["status"] == "healthy"
    client.post.side_effect = httpx.ReadTimeout("offline")
    client.get.side_effect = [httpx.ConnectError("offline"), RuntimeError("offline")]
    result = health.check_external_apis()
    assert result.status.name == "UNHEALTHY"
    assert result.details["apis"]["languagetool"]["error"] == "timeout"
    assert result.details["apis"]["pollinations"]["status"] == "unknown"


def test_log_context_restores_after_error():
    logger = logging.Logger("fixture")
    logger.run_id = "prior"

    @logs.with_correlation_id
    def emit():
        with logs.LogContext(logger, run_id="current", step="test"):
            assert logger.run_id == "current"
            record = logger.makeRecord(
                "fixture", logging.INFO, __file__, 1, "event %s", ("ok",), None
            )
            assert logs.CorrelationIdFilter().filter(record)
            data = json.loads(logs.StructuredFormatter().format(record))
            assert data["message"] == "event ok"
            assert data["correlation_id"] == logs.correlation_id_var.get()
            raise RuntimeError("expected")

    with pytest.raises(RuntimeError, match="expected"):
        emit()
    assert not hasattr(logger, "step")
    assert logger.run_id == "prior"
    assert logs.correlation_id_var.get() is None
