from unittest.mock import Mock

import httpx
import pytest

from auditor_toolkit import builtin_plugins as plugins
from auditor_toolkit.plugins import CheckContext


@pytest.fixture
def context(tmp_path):
    url = "https://example.org/"
    response = httpx.Response(
        200, request=httpx.Request("GET", url), text="<html><title>Example</title></html>"
    )
    fetcher = Mock()
    fetcher.get.return_value = response
    return CheckContext(
        url=url,
        response=response,
        fetcher=fetcher,
        run_dir=tmp_path,
        timestamp="2026-01-01T00:00:00Z",
    )


@pytest.mark.parametrize(
    "plugin",
    [
        plugins.PageAnalysisPlugin,
        plugins.SchemaPlugin,
        plugins.SecurityHeadersPlugin,
        plugins.UXSignalsPlugin,
        plugins.AxePlugin,
        plugins.PDFPlugin,
        plugins.HygienePlugin,
    ],
)
def test_static_page_evidence(context, plugin, monkeypatch):
    monkeypatch.setattr(plugins, "check_robots", lambda *args: ([], {}))
    monkeypatch.setattr(plugins, "check_sitemap", lambda *args: ([], {}))
    findings, evidence = plugin().execute(context)
    assert evidence.url == context.url
    assert evidence.observed_at == context.timestamp
    assert isinstance(findings, list)
    assert isinstance(evidence.data, dict)
