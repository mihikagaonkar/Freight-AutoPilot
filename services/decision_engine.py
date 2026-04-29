"""
Decision layer: deterministic rules first, optional AI second. Reproducible, auditable.
Sub-15s: target for typical bundles (no network to LLM when key absent).
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from app.core.decisions import PaymentDecision
from app.schemas.dux import DuxBundle
from db.models import get_connection, init_db, load_bundle, persist_run, risk_and_confidence
from services import ai_reasoner
from services.linking import EntityLink
from services.rules import evaluate_rules


def _invoke_ai(outcome, engine_decision: PaymentDecision) -> bool:
    if engine_decision == PaymentDecision.DISPUTE:
        return True
    if outcome.rules_conflict:
        return True
    if outcome.missing_context:
        return True
    return False


def run_evaluation(
    bundle: DuxBundle,
    existing_invoice_id: int | None = None,
) -> dict[str, Any]:
    """Run engine + optional AI + persist. If `existing_invoice_id` is set, skips new invoice row."""
    t0 = time.perf_counter()
    init_db()
    conn = get_connection()
    try:
        link = EntityLink(bundle)
        ex = existing_invoice_id
        outcome = evaluate_rules(bundle, link, conn, exclude_invoice_id=ex)
        engine_decision = outcome.decision
        audit_steps: list[dict[str, Any]] = [
            {
                "rule_id": r.rule_id,
                "passed": r.passed,
                "detail": r.detail,
                "severity": r.severity,
            }
            for r in outcome.results
        ]
        context = json.dumps(
            {
                "link": link.summary(),
                "missing_context": outcome.missing_context,
                "rules_conflict": outcome.rules_conflict,
                "has_contract": bundle.contract is not None,
                "has_shipment": bundle.shipment is not None,
            }
        )
        need_ai = _invoke_ai(outcome, engine_decision)
        try:
            ai = ai_reasoner.run_ai_enrichment(
                engine_decision, audit_steps, context, must_invoke=need_ai
            )
        except Exception:  # noqa: BLE001
            ai = ai_reasoner.build_deterministic_ai(engine_decision, audit_steps)
        if ai.decision != engine_decision.value:
            ai = ai.model_copy(update={"decision": engine_decision.value})
        expl = ai.explanation
        rs, confs = risk_and_confidence(engine_decision)
        bundle_dict = bundle.model_dump(mode="json")
        ids = persist_run(
            bundle,
            bundle_dict,
            engine_decision,
            rs,
            confs,
            expl,
            audit_steps,
            ai,
            conn=conn,
            existing_invoice_id=ex,
        )
    finally:
        conn.close()
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "decision": engine_decision.value,
        "entity_link": link.summary(),
        "rule_engine": {
            "decision": engine_decision.value,
            "audit_steps": audit_steps,
            "missing_context": outcome.missing_context,
            "rules_conflict": outcome.rules_conflict,
        },
        "ai_reasoning": ai.model_dump(),
        "risk_score": rs,
        "persistence": ids,
        "llm_enrichment_invoked": need_ai and bool(os.getenv("GROQ_API_KEY")),
        "elapsed_ms": round(elapsed_ms, 2),
    }


def run_evaluation_by_invoice_id(invoice_id: int) -> dict[str, Any]:
    """Load ingested DUX and evaluate (excludes this id from duplicate self-match)."""
    conn = get_connection()
    try:
        init_db(conn)
        bundle = load_bundle(conn, invoice_id)
    finally:
        conn.close()
    return run_evaluation(bundle, existing_invoice_id=invoice_id)
