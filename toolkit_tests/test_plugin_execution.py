from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from auditor_toolkit import builtin_plugins as plugins


@pytest.fixture
def ctx(tmp_path):
    response = SimpleNamespace(
        url="https://example.org/end",
        text="<h1>OK</h1>",
        headers={},
        extensions={"observed_at": "first"},
        status_code=200,
    )
    return SimpleNamespace(
        response=response,
        url="https://example.org",
        timestamp="second",
        fetcher=Mock(get=Mock(return_value=response)),
        options=None,
        run_dir=tmp_path,
    )


@pytest.mark.parametrize(
    "plugin,operation",
    [
        (plugins.PageAnalysisPlugin, "analyse_html"),
        (plugins.SchemaPlugin, "inspect_schema"),
        (plugins.SecurityHeadersPlugin, "inspect_headers"),
        (plugins.UXSignalsPlugin, "detect_conversion_signals"),
        (plugins.LinksPlugin, "validate_links"),
        (plugins.TLSPlugin, "inspect_tls"),
        (plugins.DNSPlugin, "inspect_dns"),
        (plugins.CrawlPlugin, "crawl"),
        (plugins.LycheePlugin, "run_lychee"),
        (plugins.LighthousePlugin, "run_lighthouse"),
    ],
)
def test_evidence_tracks_final_url(ctx, plugin, operation, monkeypatch):
    result = ([object()], {"operation": operation})
    check = Mock(return_value=result)
    monkeypatch.setattr(plugins, operation, check)
    findings, evidence = plugin().execute(ctx)
    assert findings == result[0]
    assert evidence.data == result[1]
    assert evidence.url == ctx.response.url
    assert evidence.observed_at == ctx.timestamp
    assert evidence.mode == ("rendered" if operation == "run_lighthouse" else "static")
    check.assert_called_once()


def test_fetch_uses_original_observation_and_rejects_http_errors(ctx, monkeypatch):
    monkeypatch.setattr("auditor_toolkit.common.validate_url", Mock())
    _, evidence = plugins.FetchPlugin().execute(ctx)
    assert evidence.observed_at == "first"
    ctx.response.status_code = 503
    with pytest.raises(ValueError, match="HTTP 503"):
        plugins.FetchPlugin().execute(ctx)


def test_hygiene_combines_all_sources(ctx, monkeypatch):
    sources = ["check_robots", "check_sitemap", "grade_security_headers", "check_mixed_content"]
    for name in sources:
        monkeypatch.setattr(plugins, name, Mock(return_value=([name], {"source": name})))
    findings, evidence = plugins.HygienePlugin().execute(ctx)
    assert findings == sources
    assert {item["source"] for item in evidence.data.values()} == set(sources)


def test_browser_maps_each_axe_node(ctx, monkeypatch):
    violation = {
        "id": "contrast",
        "help": "Contrast",
        "impact": "serious",
        "nodes": [{"target": ["main", "p"]}, {"target": ["footer"]}],
    }
    check = Mock(return_value={"evidence": {"axe": {"violations": [violation]}}})
    monkeypatch.setattr(plugins, "run_browser_checks", check)
    findings, evidence = plugins.BrowserPlugin().execute(ctx)
    assert [item.selector for item in findings] == ["main p", "footer"]
    assert all(item.severity == "high" for item in findings)
    assert evidence.mode == "rendered"


def test_flow_records_final_destination(ctx, monkeypatch):
    result = {"status": "error", "reason": "offline", "final_url": "https://example.org/contact"}
    monkeypatch.setattr(plugins, "run_flow_probe", Mock(return_value=result))
    _, evidence = plugins.FlowProbePlugin().execute(ctx)
    assert evidence.url == result["final_url"]
    assert evidence.data["reason"] == "offline"
    assert "summary" in evidence.data
