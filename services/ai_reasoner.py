"""AI reasoner via Groq (OpenAI-compatible API). Engine decision stays authoritative."""

from __future__ import annotations

import json
import os
import re
from typing import Any

from app.core.decisions import PaymentDecision
from app.schemas.ai import AiReasoningOutput

try:
    from openai import OpenAI
except ImportError:  # pragma: no cover
    OpenAI = None  # type: ignore

GROQ_BASE_URL_DEFAULT = "https://api.groq.com/openai/v1"
GROQ_MODEL_DEFAULT = "llama-3.3-70b-versatile"


def _client() -> Any | None:
    key = os.getenv("GROQ_API_KEY")
    if not key or OpenAI is None:
        return None
    base = os.getenv("GROQ_BASE_URL", GROQ_BASE_URL_DEFAULT).rstrip("/")
    return OpenAI(api_key=key, base_url=base)


def _model() -> str:
    return os.getenv("GROQ_MODEL", os.getenv("FREIGHTPAY_LLM_MODEL", GROQ_MODEL_DEFAULT))


def _parse_ai_json(text: str) -> dict[str, Any]:
    t = (text or "").strip()
    m = re.search(r"\{[\s\S]*\}\s*$", t)
    if m:
        t = m.group(0)
    return json.loads(t)


def run_ai_enrichment(
    engine_decision: PaymentDecision,
    audit_steps: list[dict[str, Any]],
    context_summary: str,
) -> AiReasoningOutput:
    """Always calls the configured LLM. No deterministic template fallback."""
    client = _client()
    if client is None:
        raise RuntimeError(
            "GROQ_API_KEY is required: AI reasoning uses only the LLM (no offline template)."
        )

    schema_hint = (
        "Respond with ONLY a JSON object with keys: "
        'decision, severity ("low"|"medium"|"high"), confidence (0-1), '
        "explanation, risk_factors (string array), recommended_action."
    )
    sys = (
        "You are a freight payment analyst. The deterministic rule engine has already set "
        f"the final payment decision to {engine_decision.value}. "
        "You must not change that outcome; your JSON must set decision to that same value. "
        "Policy context: minor monetary variances (roughly within contract rate_abs tolerance "
        "or a small de minimis gap such as about $50) are treated as REVIEW_REQUIRED when the "
        "engine says so—recommend analyst review and payment hold, not a carrier dispute. "
        "Reserve dispute-style language for the engine outcome DISPUTE or clearly material breaches. "
        "Fill explanation, risk_factors, severity, confidence, recommended_action. "
    ) + schema_hint
    user = f"Context:\n{context_summary}\nRule steps: {json.dumps(audit_steps, default=str)}"
    model_id = _model()
    print(f"[freightpay] ai_reasoner: invoking LLM (Groq) model {model_id!r}", flush=True)
    resp = client.chat.completions.create(
        model=model_id,
        messages=[{"role": "system", "content": sys}, {"role": "user", "content": user}],
        temperature=0.2,
        response_format={"type": "json_object"},
    )
    raw = (resp.choices[0].message.content or "{}").strip()
    data = _parse_ai_json(raw)
    data["decision"] = engine_decision.value
    return AiReasoningOutput.model_validate(data)
