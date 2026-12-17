from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

MODEL_PATH = Path("/Users/dd/llama-2-7b-chat.Q4_K_M.gguf")
MODEL_SHA256 = "08a5566d61d7cb6b420c3e4387a39e0078e1f2fe5f055f3a03887385304d4bfa"
MODEL_SIZE = 4_081_004_224

# Configuration
MODEL_N_CTX = 2048
MODEL_N_GPU_LAYERS = -1  # -1 = use Metal GPU acceleration on Mac

_llm_instance: Optional[Any] = None


def get_llm() -> Any:
    """Get or create the global Llama instance with Metal GPU acceleration."""
    global _llm_instance
    if _llm_instance is None:
        if not MODEL_PATH.exists():
            raise FileNotFoundError(f"Model not found at {MODEL_PATH}")
        if not verify_model(MODEL_PATH)["ready"]:
            raise ValueError("Local model integrity check failed")
        from llama_cpp import Llama

        _llm_instance = Llama(
            model_path=str(MODEL_PATH),
            n_ctx=MODEL_N_CTX,
            n_gpu_layers=MODEL_N_GPU_LAYERS,
            verbose=False
        )
    return _llm_instance


def generate_text(prompt: str, max_tokens: int = 250, temperature: float = 0.7, stop_sequences: Optional[list[str]] = None) -> str:
    """Core AI generation function using Llama.cpp."""
    if stop_sequences is None:
        stop_sequences = ["\nHuman:", "\nUser:", "\nSystem:", "###"]

    try:
        llm = get_llm()
        response = llm(
            prompt,
            max_tokens=max_tokens,
            temperature=temperature,
            stop=stop_sequences,
            echo=False
        )
    except Exception:
        raise RuntimeError("Local model generation failed") from None

    try:
        text = response["choices"][0]["text"]
    except (KeyError, IndexError, TypeError):
        raise ValueError("Invalid local model response") from None
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Invalid local model response") from None
    return text.strip()


def verify_model(path: Path = MODEL_PATH) -> dict[str, Any]:
    if not path.exists():
        return {"ready": False, "reason": "model file is missing", "path": str(path)}
    size = path.stat().st_size
    if size != MODEL_SIZE:
        return {"ready": False, "reason": "model size mismatch", "size": size, "path": str(path)}
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    actual = digest.hexdigest()
    return {"ready": actual == MODEL_SHA256, "sha256": actual, "size": size, "path": str(path)}


def fallback_drafts() -> dict[str, Any]:
    return {
        "metadata": {
            "text": "Title: Example services\nDescription: [review required]",
            "source": "template",
        },
        "platform_fix": {
            "text": "Prepare an evidence-backed fix draft for review.",
            "source": "template",
        },
        "outreach": {
            "text": "Prepare factual outreach from verified findings.",
            "source": "template",
        },
        "content_expansion": {
            "text": "Outline services, proof, FAQs, and contact details.",
            "source": "template",
        },
        "bilingual": {
            "text": "EN: [English draft]\nMI: [te reo Māori review required]",
            "source": "template",
        },
    }


def generate_drafts(context: dict[str, Any], enabled: bool = False, timeout: int = 120) -> dict[str, Any]:
    """Run the local draft worker with a wall-clock deadline and require human review."""
    fallback = {
        "status": "fallback",
        "review_required": True,
        "drafts": fallback_drafts(),
        "reason": "Local generation not requested",
    }
    for draft in fallback["drafts"].values():
        draft["review_required"] = True
    if not enabled:
        return fallback
    integrity = verify_model()
    fallback["integrity"] = integrity
    if not integrity["ready"]:
        fallback["reason"] = integrity.get("reason", "Model integrity mismatch")
        return fallback
    try:
        result = subprocess.run(
            [sys.executable, "-m", "auditor_toolkit.ai_worker"],
            input=json.dumps(context),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=True,
        )
        data = json.loads(result.stdout)
        if not isinstance(data, dict) or not isinstance(data.get("drafts"), dict) or data.get("status") != "ok" or set(data["drafts"]) != set(fallback["drafts"]):
            raise ValueError("Worker did not generate every requested draft type")
        if not all(
            isinstance(d, dict) and isinstance(d.get("text"), str) and d["text"].strip() and d.get("source") == "llama.cpp"
            for d in data["drafts"].values()
        ):
            raise ValueError("Malformed or empty generated draft")
        data["review_required"] = True
        for draft in data["drafts"].values():
            draft["review_required"] = True
        data["integrity"] = integrity
        return data
    except (subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        fallback["reason"] = f"Generation failed: {type(exc).__name__}: {str(exc)[:500]}"
        return fallback
