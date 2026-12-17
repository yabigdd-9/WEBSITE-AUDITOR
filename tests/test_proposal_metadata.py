from html.parser import HTMLParser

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
        "proposal": {"title": value, "proposal_id": value, "proposal_version": value},
    }
    page = engine.generate_html("sample", context)
    parser = Tags()
    parser.feed(page)
    assert "em" not in parser.names
    assert page.count("A &amp; B &lt;em&gt;Example&lt;/em&gt;") == 5
    assert "Review copy" in page
