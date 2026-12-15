from pathlib import Path
from unittest.mock import MagicMock

import pytest

from auditor_toolkit import flows

api = pytest.importorskip("playwright.sync_api")
URL = "https://example.org/"


@pytest.fixture
def driver(monkeypatch):
    runtime = MagicMock()
    monkeypatch.setattr(api, "sync_playwright", runtime)
    monkeypatch.setattr(flows, "validate_url", lambda url, private: None)
    browser = runtime.return_value.__enter__.return_value.chromium.launch.return_value
    context = browser.new_context.return_value
    page = context.new_page.return_value
    page.url = URL
    page.screenshot.side_effect = lambda path, timeout: Path(path).write_bytes(b"snapshot")
    page.on.side_effect = lambda event, handler: handler(ValueError("render"))
    targets = {}
    page.locator.side_effect = lambda selector: targets.setdefault(selector, MagicMock())
    for selectors in (
        flows._CTA_SELECTORS,
        flows._FORM_SELECTORS,
        flows._PHONE_SELECTORS,
        flows._MAILTO_SELECTORS,
    ):
        for selector in selectors:
            page.locator(selector).first.count.return_value = 0
    cta = page.locator(flows._CTA_SELECTORS[0]).first
    cta.inner_text.return_value = "Contact us"
    form = page.locator(flows._FORM_SELECTORS[0]).first
    yield context, page, cta, form
    browser.close.assert_called_once()


@pytest.mark.parametrize("failure", [False, True])
def test_validation_stops_before_submission(tmp_path, driver, failure):
    context, page, cta, form = driver
    cta.count.return_value = form.count.return_value = 1
    fields = form.locator.return_value
    fields.evaluate_all.return_value = [{"name": "email", "required": True}, {"required": False}]
    probe = fields.first
    probe.evaluate.return_value = {"valid": True}
    if failure:
        probe.fill.side_effect = RuntimeError("readonly")
    result = flows.run_flow_probe(URL, tmp_path)
    assert result["status"] == "ok"
    evidence = result["evidence"]
    assert evidence["outcome"]["required_fields"] == 1
    assert evidence["outcome"]["reason"] == "safe_test_not_authorized"
    assert evidence["steps"][-1]["detail"]["tested"] is not failure
    assert evidence["console_errors"] == ["render"]
    assert len(list(tmp_path.glob("*.png"))) == 6
    if not failure:
        assert probe.fill.call_args.args == ("",)
    form.click.assert_not_called()
    guard = context.route.call_args.args[1]
    for method in ("GET", "POST"):
        route = MagicMock()
        route.request.method = method
        route.request.url = URL
        guard(route)
        assert route.abort.called == (method == "POST")
        assert route.continue_.called == (method == "GET")


@pytest.mark.parametrize(
    "scenario,reason",
    [
        ("none", "no_primary_cta_found"),
        ("blocked", "cta_click_failed"),
        ("phone", "no_form_or_booking_widget"),
        ("email", "no_form_or_booking_widget"),
    ],
)
def test_partial_flows(tmp_path, driver, scenario, reason):
    _, page, cta, _ = driver
    page.screenshot.side_effect = OSError("full")
    cta.count.return_value = int(scenario != "none")
    if scenario == "blocked":
        cta.click.side_effect = TimeoutError("blocked")
    fallback = {"phone": flows._PHONE_SELECTORS[0], "email": flows._MAILTO_SELECTORS[0]}.get(
        scenario
    )
    if fallback:
        page.locator(fallback).first.count.return_value = 1
    evidence = flows.run_flow_probe(URL, tmp_path)["evidence"]
    assert evidence["steps"][0]["screenshot_error"] == "full"
    assert evidence["outcome"]["reason"] == reason
    assert evidence["outcome"].get("conversion_fallback") == fallback


def test_navigation_failure(tmp_path, driver):
    driver[1].goto.side_effect = TimeoutError("offline")
    assert flows.run_flow_probe(URL, tmp_path)["reason"] == "offline"
    assert flows.run_flow_probe(URL, tmp_path, enabled=False)["status"] == "skipped"
