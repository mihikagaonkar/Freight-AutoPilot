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
# Llama 3.x "versatile" on Groq (see Groq model list). Deprecated: llama-3.2-3b-preview (~3B).
GROQ_MODEL_DEFAULT = "llama-3.3-70b-versatile"


def _client() -> Any | None:
    key = os.getenv("GROQ_API_KEY")
    if not key or OpenAI is None:
        return None
    base = os.getenv("GROQ_BASE_URL", GROQ_BASE_URL_DEFAULT).rstrip("/")
    return OpenAI(api_key=key, base_url=base)


def _model() -> str:
    return os.getenv("GROQ_MODEL", os.getenv("FREIGHTPAY_LLM_MODEL", GROQ_MODEL_DEFAULT))


def _severity_for(decision: PaymentDecision) -> str:
    if decision == PaymentDecision.DISPUTE:
        return "high"
    if decision == PaymentDecision.REVIEW_REQUIRED:
        return "medium"
    return "low"


def _confidence_for(decision: PaymentDecision) -> float:
    if decision == PaymentDecision.AUTO_APPROVE:
        return 0.98
    if decision == PaymentDecision.REVIEW_REQUIRED:
        return 0.65
    return 0.9


def build_deterministic_ai(
    engine_decision: PaymentDecision,
    audit_steps: list[dict[str, Any]],
) -> AiReasoningOutput:
    risk_factors = [
        f"{s.get('rule_id')}: {s.get('detail')}"
        for s in audit_steps
        if not s.get("passed", True)
    ]
    if not risk_factors and engine_decision == PaymentDecision.AUTO_APPROVE:
        risk_factors = ["No failed checks in the rule engine."]
    ex_parts = [f"Engine decision: {engine_decision.value}."]
    for s in audit_steps:
        st = "pass" if s.get("passed") else "fail"
        ex_parts.append(f"{s.get('rule_id')}: {st} - {s.get('detail')}")
    action = (
        "Process payment"
        if engine_decision == PaymentDecision.AUTO_APPROVE
        else (
            "Hold for analyst review"
            if engine_decision == PaymentDecision.REVIEW_REQUIRED
            else "Initiate carrier dispute and hold pay"
        )
    )
    return AiReasoningOutput(
        decision=engine_decision.value,  # type: ignore[arg-type]
        severity=_severity_for(engine_decision),  # type: ignore[arg-type]
        confidence=_confidence_for(engine_decision),
        explanation=" ".join(ex_parts),
        risk_factors=risk_factors,
        recommended_action=action,
    )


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
    must_invoke: bool,
) -> AiReasoningOutput:
    base = build_deterministic_ai(engine_decision, audit_steps)
    if not must_invoke or _client() is None:
        return base

    schema_hint = (
        "Respond with ONLY a JSON object with keys: "
        'decision, severity ("low"|"medium"|"high"), confidence (0-1), '
        "explanation, risk_factors (string array), recommended_action."
    )
    sys = (
        "You are a freight payment analyst. The deterministic rule engine has already set "
        f"the final payment decision to {engine_decision.value}. "
        "You must not change that outcome; your JSON must set decision to that same value. "
        "Fill explanation, risk_factors, severity, confidence, recommended_action. "
    ) + schema_hint
    user = f"Context:\n{context_summary}\nRule steps: {json.dumps(audit_steps, default=str)}"
    resp = _client().chat.completions.create(
        model=_model(),
        messages=[{"role": "system", "content": sys}, {"role": "user", "content": user}],
        temperature=0.2,
        response_format={"type": "json_object"},
    )
    raw = (resp.choices[0].message.content or "{}").strip()
    data = _parse_ai_json(raw)
    data["decision"] = engine_decision.value
    return AiReasoningOutput.model_validate(data)
