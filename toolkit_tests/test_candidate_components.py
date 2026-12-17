"""Offline checks for registry isolation, model integrity and evidence grading."""
import hashlib
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from auditor_toolkit import ai, faults, registry


def test_registry_keeps_class_identity_and_isolates_instances(monkeypatch):
    class Check:
        pass

    monkeypatch.setattr(registry, "registry", registry.AuditRegistry())
    registry.register_check("sample", Check)
    assert registry.get_check("sample") is Check
    assert registry.AuditRegistry().get("sample") is None
    with pytest.raises(ValueError):
        registry.register_check(" ", Check)
    with pytest.raises(ValueError):
        registry.register_check("other", Check())
    assert registry.list_checks() == ["sample"]


def test_local_model_checks_contents_before_loading_and_reuses_instance(monkeypatch, tmp_path):
    path = tmp_path / "sample.gguf"
    monkeypatch.setattr(ai, "MODEL_PATH", path)
    monkeypatch.setattr(ai, "_llm_instance", None)
    monkeypatch.setattr(ai, "MODEL_SIZE", 4)
    monkeypatch.setattr(ai, "MODEL_SHA256", hashlib.sha256(b"good").hexdigest())
    loader = Mock()
    monkeypatch.setitem(sys.modules, "llama_cpp", SimpleNamespace(Llama=loader))
    with pytest.raises(FileNotFoundError):
        ai.get_llm()
    path.write_bytes(b"oops")
    with pytest.raises(ValueError, match="integrity"):
        ai.get_llm()
    loader.assert_not_called()
    path.write_bytes(b"good")
    model = loader.return_value
    model.return_value = {"choices": [{"text": "  Example  "}]}
    assert ai.generate_text("sample") == "Example"
    assert model.call_args.kwargs["echo"] is False
    assert "###" in model.call_args.kwargs["stop"]
    model.return_value = {"choices": []}
    with pytest.raises(ValueError, match="Invalid local model"):
        ai.generate_text("sample", stop_sequences=["END"])
    assert model.call_args.kwargs["stop"] == ["END"]
    loader.assert_called_once()


@pytest.mark.parametrize(("finding", "expected"), [
    ({}, "UNKNOWN"),
    ({"observed": True, "reproducibility": False}, "MODERATE"),
    ({"observed": True}, "STRONG"),
    ({"observed": True, "confidence": "observed"}, "PROVEN"),
    ({"observed": True, "confidence": "heuristic"}, "WEAK"),
])
def test_group_confidence_tracks_evidence(finding, expected):
    group, = faults.group_root_causes([finding])
    assert group["confidence"] == expected
    assert group["composite_severity"] == 0.5
    assert group["severity_label"] == "MEDIUM"


@pytest.mark.parametrize(("score", "label"), [
    (0.0, "NEGLIGIBLE"), (0.2, "LOW"), (0.4, "MEDIUM"), (0.6, "HIGH"), (0.8, "CRITICAL"),
])
def test_severity_boundaries(score, label):
    assert faults._severity_label(score) == label
