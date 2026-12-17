import hashlib
import sys
from types import SimpleNamespace

import pytest

from auditor_toolkit import ai
from auditor_toolkit.faults import group_root_causes


def test_check_registry_lookup_and_isolation(monkeypatch):
    from auditor_toolkit import registry

    class SyntheticCheck:
        pass

    isolated = registry.AuditRegistry()
    monkeypatch.setattr(registry, "registry", isolated)
    assert registry.get_check("missing") is None
    registry.register_check("fixture", SyntheticCheck)
    assert registry.list_checks() == ["fixture"]
    assert registry.get_check("fixture") is SyntheticCheck
    assert registry.AuditRegistry().list() == []


@pytest.mark.parametrize(
    "check, evidence, severity, confidence",
    [
        ("fetch", {"observed": True, "confidence": "observed"}, "CRITICAL", "PROVEN"),
        ("headers", {"observed": True}, "HIGH", "STRONG"),
        ("axe", {"observed": True, "reproducibility": False}, "MEDIUM", "MODERATE"),
        ("visual_overlap", {"confidence": "heuristic"}, "LOW", "WEAK"),
        ("unknown", {}, "MEDIUM", "UNKNOWN"),
    ],
)
def test_single_finding_severity_does_not_imply_confidence(check, evidence, severity, confidence):
    (group,) = group_root_causes([{"check": check, **evidence}])
    assert group["severity_label"] == severity
    assert group["confidence"] == confidence
    assert not group["likely"]


@pytest.fixture
def model(monkeypatch, tmp_path):
    path = tmp_path / "fixture.gguf"
    monkeypatch.setattr(ai, "MODEL_PATH", path)
    monkeypatch.setattr(ai, "MODEL_SIZE", 4)
    monkeypatch.setattr(ai, "MODEL_SHA256", hashlib.sha256(b"good").hexdigest())
    monkeypatch.setattr(ai, "_llm_instance", None)
    return path


def test_model_rejects_missing_truncated_and_tampered_files(monkeypatch, model):
    def forbidden(**kwargs):
        pytest.fail("unverified weights reached the loader")

    monkeypatch.setitem(sys.modules, "llama_cpp", SimpleNamespace(Llama=forbidden))
    with pytest.raises(FileNotFoundError):
        ai.get_llm()
    for contents in (b"x", b"evil"):
        model.write_bytes(contents)
        with pytest.raises(ValueError):
            ai.get_llm()


def test_verified_model_reused_and_errors_redacted(monkeypatch, model):
    model.write_bytes(b"good")
    loads = []
    calls = []

    def generate(prompt, **options):
        calls.append(options)
        if prompt == "fail":
            raise RuntimeError("private-sentinel")
        return {"choices": [{"text": "  synthetic draft "}]}

    def load(**options):
        loads.append(options)
        return generate

    monkeypatch.setitem(sys.modules, "llama_cpp", SimpleNamespace(Llama=load))
    assert ai.generate_text("fixture") == "synthetic draft"
    assert ai.generate_text("fail", stop_sequences=["END"]) == "[AI Error: RuntimeError]"
    assert len(loads) == 1 and loads[0]["model_path"] == str(model)
    assert calls[0]["echo"] is False and "###" in calls[0]["stop"]
    assert calls[1]["stop"] == ["END"]
