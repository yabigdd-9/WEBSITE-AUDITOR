from pathlib import Path
from unittest.mock import MagicMock

import pytest

from auditor_toolkit import flows


@pytest.mark.parametrize("scenario", ["absent", "click_failure", "no_form", "form", "offline"])
def test_flow_outcomes_and_no_submission(scenario, tmp_path, monkeypatch):
    api = pytest.importorskip("playwright.sync_api")
    factory = MagicMock()
    monkeypatch.setattr(api, "sync_playwright", factory)
    monkeypatch.setattr(flows, "validate_url", lambda *args: None)
    browser = factory.return_value.__enter__.return_value.chromium.launch.return_value
    context = browser.new_context.return_value
    page = context.new_page.return_value
    page.url = "https://example.org"
    page.screenshot.side_effect = lambda path, **kw: Path(path).write_bytes(b"screen")
    target = page.locator.return_value.first
    target.inner_text.return_value = "Contact"
    target.count.return_value = int(scenario != "absent")
    if scenario == "offline":
        page.goto.side_effect = RuntimeError("offline")
    if scenario == "click_failure":
        target.click.side_effect = RuntimeError("hidden")
    if scenario == "no_form":
        target.click.side_effect = lambda **kw: setattr(target.count, "return_value", 0)
    target.locator.return_value.evaluate_all.return_value = [{"name": "email", "required": True}]
    result = flows.run_flow_probe(page.url, tmp_path)
    browser.close.assert_called_once()
    guard = context.route.call_args.args[1]
    route = MagicMock()
    route.request.method = "POST"
    route.request.url = page.url
    guard(route)
    route.abort.assert_called_once()
    route.continue_.assert_not_called()
    evidence = result["evidence"]
    findings, summary = flows.flow_findings(evidence, page.url, result["status"])
    if scenario == "offline":
        assert result["status"] == "error" and findings
        return
    assert result["status"] == "ok", result
    assert summary["outcome"]["reached_final"] is False
    if scenario == "form":
        assert summary["outcome"]["reason"] == "safe_test_not_authorized"
        assert summary["outcome"]["form_fields"] == 1
        target.click.assert_called_once()
    else:
        assert findings
