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


def test_fetch_evidence_and_failure(context, monkeypatch):
    monkeypatch.setattr("auditor_toolkit.common.validate_url", Mock())
    context.response.extensions["redirect_chain"] = ["https://example.org/start"]
    _, evidence = plugins.FetchPlugin().execute(context)
    assert evidence.data["redirects"] == context.response.extensions["redirect_chain"]
    assert evidence.data["status_code"] == 200
    context.response.status_code = 404
    with pytest.raises(ValueError, match="HTTP 404"):
        plugins.FetchPlugin().execute(context)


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


@pytest.mark.parametrize(
    "plugin,adapter",
    [
        (plugins.TLSPlugin, "inspect_tls"),
        (plugins.DNSPlugin, "inspect_dns"),
        (plugins.CrawlPlugin, "crawl"),
        (plugins.LycheePlugin, "run_lychee"),
        (plugins.LighthousePlugin, "run_lighthouse"),
        (plugins.LinksPlugin, "validate_links"),
    ],
)
def test_external_checks_preserve_results(context, plugin, adapter, monkeypatch):
    probe = Mock(return_value=(["finding"], {"source": adapter}))
    monkeypatch.setattr(plugins, adapter, probe)
    findings, evidence = plugin().execute(context)
    assert context.url in probe.call_args.args
    assert findings == ["finding"]
    assert evidence.data == {"source": adapter}
