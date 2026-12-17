import pytest

from auditor_toolkit import ai


@pytest.mark.parametrize("phase", ["load", "generate", "decode"])
def test_local_failure_does_not_disclose_private_input(monkeypatch, phase):
    def load():
        if phase == "load":
            raise OSError("private-model-path")
        return generate

    def generate(prompt, **kwargs):
        if phase == "generate":
            raise RuntimeError(prompt)
        return {"choices": [{"text": object()}]}

    monkeypatch.setattr(ai, "get_llm", load)
    with pytest.raises((ValueError, RuntimeError)) as error:
        ai.generate_text("private-prompt")
    assert "private-" not in str(error.value)
    assert error.value.__suppress_context__


@pytest.mark.parametrize("text", ["  ", b"draft"])
def test_local_generation_requires_nonempty_text(monkeypatch, text):
    monkeypatch.setattr(ai, "get_llm", lambda: lambda *a, **kw: {"choices": [{"text": text}]})
    with pytest.raises(ValueError, match="Invalid local model"):
        ai.generate_text("fixture")
