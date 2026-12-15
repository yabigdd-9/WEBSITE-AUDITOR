from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("playwright.sync_api")

from auditor_toolkit.proof.capture import browser_capture as capture
from auditor_toolkit.proof.schema import CaptureEnvironment, IssueRegion
from auditor_toolkit.proof.verify import finder


@pytest.fixture
def page(monkeypatch):
    factory = MagicMock()
    monkeypatch.setattr(capture, "sync_playwright", factory)
    monkeypatch.setattr(finder, "sync_playwright", factory)
    browser = factory.return_value.__enter__.return_value.chromium.launch.return_value
    page = browser.new_context.return_value.new_page.return_value
    page.url = "https://example.org/"
    page.viewport_size = {"width": 1280, "height": 900}
    page.screenshot.side_effect = lambda path, full_page: Path(path).write_bytes(b"image")
    page.content.return_value = "<main>Test</main>"
    el = page.wait_for_selector.return_value
    el.evaluate.return_value = "<main>Test</main>"
    el.bounding_box.return_value = dict(x=1.5, y=2, width=30, height=40)
    return page


@pytest.mark.parametrize("after", [True, False])
def test_capture_artifacts_and_errors(page, tmp_path, after):
    callbacks = {}
    page.on.side_effect = callbacks.__setitem__

    def navigate(*args, **kwargs):
        for level in ("log", "error"):
            callbacks["console"](SimpleNamespace(type=level, text=level))
        for code in (200, 404):
            callbacks["response"](SimpleNamespace(status=code, url=page.url, request=SimpleNamespace(method="GET")))

    page.goto.side_effect = navigate
    opts = dict(output_dir=str(tmp_path), env=CaptureEnvironment(), issue_region=IssueRegion(finding_id="id", selector="main"))
    if after:
        state = capture.capture_after(page.url, "id", "fix", **opts)
        assert state.proposed_fix_id == "fix"
    else:
        state = capture.capture_before(page.url, **opts)
        assert state.issue_region.bounding_box["width"] == 30
    assert state.console_errors == ["error"]
    assert state.network_requests == [{"status": 404, "url": page.url, "method": "GET"}]
    assert state.screenshot.sha256 == sha256(b"image").hexdigest()
    assert Path(state.dom_snapshot.html_path).read_text() == page.content.return_value


def test_find_region_and_missing_element(page):
    region = finder.extract_issue_region(page.url, "id", "main")
    assert region.bounding_box == dict(x=1, y=2, width=30, height=40)
    assert region.outer_html_snippet == page.content.return_value
    page.wait_for_selector.return_value = None
    assert finder.extract_issue_region(page.url, "id", "aside").description == "Element not found"
