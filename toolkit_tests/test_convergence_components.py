from auditor_toolkit import web_components


def test_calculator_saved_with_interactive_estimate(tmp_path):
    path = tmp_path / "nested" / "calculator.html"
    web_components.save_web_calculator(str(path))
    page = path.read_text(encoding="utf-8")
    assert page == web_components.generate_web_calculator_html()
    assert "<input" in page
    assert "function updateEstimate(" in page
    assert "updateEstimate();" in page
