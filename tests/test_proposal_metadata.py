from html.parser import HTMLParser

import pytest

from proposal_quote_intelligence.proposal_engine import reporting


class Tags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.names = []

    def handle_starttag(self, tag, attrs):
        self.names.append(tag)


def test_proposal_metadata_is_literal_text(monkeypatch):
    engine = reporting.ReportingEngine()
    monkeypatch.setattr(engine, "jinja_env", object())
    monkeypatch.setattr(engine, "generate_markdown", lambda *_: "Review copy")
    value = "A & B <em>Example</em>"
    context = {
        "business": {"name": value},
        "website": {"url": value},
        "proposal": {"created_at": "2026-12-17T12:00:00Z", "title": value, "proposal_id": value, "proposal_version": value},
    }
    page = engine.generate_html("sample", context)
    parser = Tags()
    parser.feed(page)
    assert "em" not in parser.names
    assert page.count("A &amp; B &lt;em&gt;Example&lt;/em&gt;") == 5
    assert "Review copy" in page
    assert "2026-12-17" in page


def test_missing_renderer_never_returns_html_as_pdf(monkeypatch, tmp_path):
    monkeypatch.setattr(reporting, "WEASYPRINT_AVAILABLE", False)
    destination = tmp_path / "report.pdf"
    with pytest.raises(RuntimeError, match="WeasyPrint"):
        reporting.ReportingEngine().generate_pdf("sample", {}, destination)
    assert not destination.exists()


def test_pdf_export_uses_renderer_bytes(monkeypatch, tmp_path):
    class Renderer:
        def __init__(self, string):
            assert string == "<p>Review</p>"

        def write_pdf(self):
            return b"%PDF-1.7 fixture"

    monkeypatch.setattr(reporting, "WEASYPRINT_AVAILABLE", True)
    monkeypatch.setattr(reporting, "HTML", Renderer, raising=False)
    engine = reporting.ReportingEngine()
    monkeypatch.setattr(engine, "generate_html", lambda *_: "<p>Review</p>")
    destination = tmp_path / "report.pdf"
    assert engine.generate_pdf("sample", {}, destination) == destination.read_bytes()


def test_all_bundled_proposal_fields_reach_templates():
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "templates" / "proposals"
    templates = list(root.glob("*.md"))
    assert templates
    engine = reporting.ReportingEngine(str(root))
    for template in templates:
        fields = re.findall(r"{{\s*(\w+)\s*}}", template.read_text())
        data = {field: f"Sample {index}" for index, field in enumerate(fields)}
        context = engine._prepare_context(data)
        for key, value in data.items():
            assert context[key] == value
        if reporting.JINJA2_AVAILABLE:
            rendered = engine.generate_proposal(data, template.stem)
            assert all(value in rendered for value in data.values())


def test_missing_fields_and_lists_are_explicit():
    context = reporting.ReportingEngine()._prepare_context({
        "evidence_refs": ["Observation A", "Observation B"],
        "optional_addons": [], "estimated_investment": 0,
    })
    assert context["evidence"] == "- Observation A\n- Observation B"
    assert context["estimated_investment"] == 0
    assert context["optional_items"] == context["next_step"] == "Not supplied"
