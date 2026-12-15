from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from auditor_toolkit import browser

api = pytest.importorskip("playwright.async_api")


@pytest.fixture
def chromium(monkeypatch):
    runtime = MagicMock()
    monkeypatch.setattr(api, "async_playwright", runtime)
    instance = AsyncMock()
    runtime.return_value.__aenter__.return_value.chromium.launch = AsyncMock(return_value=instance)
    yield instance
    instance.close.assert_awaited_once()


def test_visual_pack_keeps_capture_failures_and_redacts_cookie_values(
    tmp_path, chromium, monkeypatch
):
    monkeypatch.setattr(browser, "validate_url", MagicMock())
    ctx = chromium.new_context.return_value
    ctx.cookies.return_value = [
        dict(
            name="test",
            domain="example.org",
            httpOnly=True,
            secure=True,
            sameSite="Strict",
            value="private",
        )
    ]
    page = ctx.new_page.return_value
    page.on = MagicMock(side_effect=lambda event, callback: callback("render error"))
    page.screenshot.side_effect = lambda path, **kwargs: Path(path).write_bytes(b"png")
    page.evaluate.side_effect = [{"landmarks": []}, {"paint": []}, {"passes": 1}, {"width": 390}]
    page.locator = MagicMock()
    nodes = page.locator.return_value
    nodes.evaluate_all = AsyncMock(return_value=[])
    nodes.first.count = AsyncMock(side_effect=[1, 0, 0, 1])
    nodes.first.bounding_box = AsyncMock(
        side_effect=[dict(x=0, y=0, width=30, height=12), TimeoutError("hidden")]
    )
    asset = tmp_path / "test.js"
    asset.touch()
    result = browser.run_browser_checks("https://example.org", tmp_path, axe_path=asset)
    assert result["status"] == "ok", result
    evidence = result["evidence"]
    assert evidence["console_errors"] == ["render error"]
    assert "value" not in evidence["consent"]["cookies_before_interaction"][0]
    visual = evidence["visual_pack"]
    assert set(visual["viewports"]) == {"mobile", "desktop", "tablet"}
    assert visual["crops"][0]["name"] == "hero"
    assert visual["crop_errors"][0]["name"] == "navigation"
    assert evidence["axe"]["passes"] == 1


def test_pdf_uses_temporary_output(tmp_path, chromium):
    page = chromium.new_page.return_value
    page.pdf.side_effect = lambda path, **kwargs: Path(path).write_bytes(b"pdf")
    target = tmp_path / "final.pdf"
    source = tmp_path / "report.html"
    source.write_text("hello")
    browser.export_pdf(source, target)
    assert target.read_bytes() == b"pdf"
    assert not target.with_suffix(".tmp.pdf").exists()
    page.goto.assert_awaited_once_with(source.resolve().as_uri())
