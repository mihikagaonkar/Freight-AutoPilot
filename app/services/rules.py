"""Deterministic rules — primary system of record. No LLM in this module."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
import sqlite3

from app.core.decisions import PaymentDecision
from app.schemas.dux import DuxBundle
from app.services.linking import EntityLink

DUPLICATE = "INVOICE_DUPLICATE"
RATE = "CONTRACT_RATE_COMPLIANCE"
RATE_AGREED = "AGREED_RATE_VS_INVOICE_BASE"
DELIVERY = "SHIPMENT_DELIVERY_VALIDATION"
ACCESSORIAL = "ACCESSORIAL_CHARGE_VALIDATION"
RECON = "TOTAL_RECONCILIATION"
LINK = "LINK_SHIPMENT"
ALIGN = "INVOICE_SHIPMENT_ID_MATCH"
CARRIER = "CARRIER_ALIGNMENT"


@dataclass
class RuleResult:
    rule_id: str
    passed: bool
    detail: str
    severity: str  # "block" | "warn" | "info"
    is_major: bool  # if failed: True -> dispute path, False -> review path (when not overridden)


@dataclass
class RuleEngineOutcome:
    decision: PaymentDecision
    results: list[RuleResult] = field(default_factory=list)
    missing_context: bool = False
    rules_conflict: bool = False
    need_dispute_justification: bool = False


def _line_sum(inv) -> Decimal:
    s = sum((li.amount for li in inv.line_items), start=Decimal("0"))
    s += sum((a.amount for a in inv.accessorial_charges), start=Decimal("0"))
    return s


def _base_freight(inv) -> Decimal:
    return sum((li.amount for li in inv.line_items), start=Decimal("0"))


def _tolerance_cap(contract) -> tuple[Decimal, str]:
    th = contract.tolerance_thresholds
    try:
        ra = Decimal(str(th.get("rate_abs", "0") or "0"))
    except Exception:  # noqa: BLE001
        ra = Decimal("0")
    try:
        rp = Decimal(str(th.get("rate_pct", "0") or "0"))
    except Exception:  # noqa: BLE001
        rp = Decimal("0")
    cr = contract.contracted_rate
    cap = max(ra, cr * rp / Decimal(100) if cr else Decimal("0"))
    return cap, f"abs={ra} pct={rp} effective_cap={cap}"


def _is_duplicate(
    conn: sqlite3.Connection | None, invoice_number: str, carrier_name: str
) -> bool:
    if not conn:
        return False
    r = conn.execute(
        "SELECT 1 FROM invoices WHERE invoice_number = ? AND carrier_name = ?",
        (invoice_number, carrier_name),
    ).fetchone()
    return r is not None


def _delivery_ok(status: str) -> bool:
    s = (status or "").strip().upper()
    if not s:
        return False
    return s in {"DELIVERED", "COMPLETE", "COMPLETED", "DLD", "D"}


def _delivery_minor(status: str) -> bool:
    s = (status or "").strip().upper()
    if not s:
        return False
    if _delivery_ok(status):
        return True
    return s in {
        "IN_TRANSIT",
        "OUT_FOR_DELIVERY",
        "PENDING",
        "OPEN",
        "BOOKED",
        "DISPATCHED",
    }


def evaluate_rules(
    bundle: DuxBundle, link: EntityLink, conn: sqlite3.Connection | None = None
) -> RuleEngineOutcome:
    results: list[RuleResult] = []
    inv = bundle.invoice
    missing_context = not bundle.contract or not bundle.shipment

    # 1) Duplicate
    if conn and _is_duplicate(conn, inv.invoice_number, inv.carrier_name):
        results.append(
            RuleResult(
                rule_id=DUPLICATE,
                passed=False,
                detail="Invoice number already exists for this carrier in the system (possible duplicate pay).",
                severity="block",
                is_major=True,
            )
        )
    else:
        results.append(
            RuleResult(
                rule_id=DUPLICATE,
                passed=True,
                detail="No prior invoice record for this carrier and invoice number.",
                severity="info",
                is_major=True,
            )
        )

    # 2) Link: shipment
    if not link.shipment_key and not bundle.shipment:
        results.append(
            RuleResult(
                rule_id=LINK,
                passed=False,
                detail="No shipment_id on invoice and no shipment object present.",
                severity="block",
                is_major=True,
            )
        )
    else:
        results.append(
            RuleResult(
                rule_id=LINK,
                passed=True,
                detail="Shipment reference available (invoice and/or payload).",
                severity="info",
                is_major=True,
            )
        )

    if bundle.shipment and inv.shipment_id and not link.shipment_ids_aligned():
        results.append(
            RuleResult(
                rule_id=ALIGN,
                passed=False,
                detail="Invoice shipment_id does not match provided shipment.shipment_id.",
                severity="block",
                is_major=True,
            )
        )
    else:
        results.append(
            RuleResult(
                rule_id=ALIGN,
                passed=True,
                detail="Invoice and shipment IDs align (or not both specified).",
                severity="info",
                is_major=True,
            )
        )

    if bundle.contract and not link.carrier_match():
        results.append(
            RuleResult(
                rule_id=CARRIER,
                passed=False,
                detail="Invoice carrier does not match contract carrier_name.",
                severity="block",
                is_major=True,
            )
        )
    else:
        results.append(
            RuleResult(
                rule_id=CARRIER,
                passed=True,
                detail="Carriers match or contract not supplied.",
                severity="info",
                is_major=True,
            )
        )

    # 3) Total reconciliation
    computed = _line_sum(inv)
    if inv.total_amount != computed:
        results.append(
            RuleResult(
                rule_id=RECON,
                passed=False,
                detail=f"Line items plus accessorials {computed} != total_amount {inv.total_amount}.",
                severity="block",
                is_major=True,
            )
        )
    else:
        results.append(
            RuleResult(
                rule_id=RECON,
                passed=True,
                detail="Total reconciles to line items and accessorials.",
                severity="info",
                is_major=True,
            )
        )

    # 4) Contract rate vs linehaul and vs shipment agreed_rate
    if bundle.contract and bundle.contract.carrier_name:
        base = _base_freight(inv)
        cr = bundle.contract.contracted_rate
        cap, cap_detail = _tolerance_cap(bundle.contract)
        adiff = abs(base - cr)
        if adiff <= cap:
            results.append(
                RuleResult(
                    rule_id=RATE,
                    passed=True,
                    detail=f"Base freight {base} within contract {cr} ({cap_detail}).",
                    severity="info",
                    is_major=True,
                )
            )
        elif cap > 0 and adiff <= cap * Decimal(2):
            results.append(
                RuleResult(
                    rule_id=RATE,
                    passed=False,
                    detail=f"Base freight {base} moderately outside contract {cr} (cap {cap}) — {cap_detail}.",
                    severity="warn",
                    is_major=False,
                )
            )
        else:
            results.append(
                RuleResult(
                    rule_id=RATE,
                    passed=False,
                    detail=f"Base freight {base} materially exceeds tolerance vs contract {cr} ({cap_detail}).",
                    severity="block",
                    is_major=True,
                )
            )
        if bundle.shipment and bundle.shipment.agreed_rate is not None:
            ar = bundle.shipment.agreed_rate
            dr = abs(base - ar)
            if dr > cap:
                results.append(
                    RuleResult(
                        rule_id=RATE_AGREED,
                        passed=False,
                        detail=f"Base {base} differs from shipment agreed_rate {ar} beyond {cap} — verify execution.",
                        severity="block" if dr > cap * 2 else "warn",
                        is_major=dr > cap * 2,
                    )
                )
            else:
                results.append(
                    RuleResult(
                        rule_id=RATE_AGREED,
                        passed=True,
                        detail=f"Base freight {base} aligns with agreed_rate {ar} within cap {cap}.",
                        severity="info",
                        is_major=True,
                    )
                )
    else:
        results.append(
            RuleResult(
                rule_id=RATE,
                passed=True,
                detail="Contract not provided; rate compliance not evaluated.",
                severity="info",
                is_major=True,
            )
        )

    # 5) Delivery
    if bundle.shipment:
        ds = bundle.shipment.delivery_status
        if not ds or not (ds or "").strip():
            results.append(
                RuleResult(
                    rule_id=DELIVERY,
                    passed=False,
                    detail="Missing delivery_status on shipment — cannot confirm delivery execution.",
                    severity="warn",
                    is_major=False,
                )
            )
        elif not _delivery_ok(ds):
            if _delivery_minor(ds):
                results.append(
                    RuleResult(
                        rule_id=DELIVERY,
                        passed=False,
                        detail=f"Delivery not complete (status {ds!r}) — in progress.",
                        severity="warn",
                        is_major=False,
                    )
                )
            else:
                results.append(
                    RuleResult(
                        rule_id=DELIVERY,
                        passed=False,
                        detail=f"Delivery not successful for payment (status {ds!r}).",
                        severity="block",
                        is_major=True,
                    )
                )
        else:
            results.append(
                RuleResult(
                    rule_id=DELIVERY,
                    passed=True,
                    detail="Delivery status indicates complete delivery.",
                    severity="info",
                    is_major=True,
                )
            )
    else:
        results.append(
            RuleResult(
                rule_id=DELIVERY,
                passed=False,
                detail="No shipment; delivery not validated (missing context).",
                severity="warn",
                is_major=False,
            )
        )

    # 6) Accessorials
    a_rules = bundle.contract.accessorial_rules if bundle.contract else []
    if not inv.accessorial_charges:
        results.append(
            RuleResult(
                rule_id=ACCESSORIAL,
                passed=True,
                detail="No accessorial charges on invoice.",
                severity="info",
                is_major=True,
            )
        )
    elif a_rules:
        by_code = {r.code: r for r in a_rules}
        for acc in inv.accessorial_charges:
            arule = by_code.get(acc.code)
            if arule is None or not arule.allowed:
                results.append(
                    RuleResult(
                        rule_id=ACCESSORIAL,
                        passed=False,
                        detail=f"Accessorial {acc.code!r} not allowed or missing from contract rules.",
                        severity="block",
                        is_major=True,
                    )
                )
            elif arule.max_amount is not None and acc.amount > arule.max_amount:
                results.append(
                    RuleResult(
                        rule_id=ACCESSORIAL,
                        passed=False,
                        detail=f"Accessorial {acc.code!r} amount {acc.amount} over max {arule.max_amount}.",
                        severity="block",
                        is_major=True,
                    )
                )
        if not any(
            r.rule_id == ACCESSORIAL and not r.passed for r in results
        ) and by_code:
            results.append(
                RuleResult(
                    rule_id=ACCESSORIAL,
                    passed=True,
                    detail="All accessorials conform to accessorial_rules.",
                    severity="info",
                    is_major=True,
                )
            )
    elif inv.accessorial_charges and bundle.contract and not a_rules:
        results.append(
            RuleResult(
                rule_id=ACCESSORIAL,
                passed=True,
                detail="Accessorials present; contract has no accessorial_rules (per-code checks skipped).",
                severity="info",
                is_major=True,
            )
        )
    else:
        results.append(
            RuleResult(
                rule_id=ACCESSORIAL,
                passed=False,
                detail="Accessorials on invoice but no contract in payload to validate them.",
                severity="warn",
                is_major=False,
            )
        )

    # --- Aggregate: any block failure -> DISPUTE; else any warn -> REVIEW; else APPROVE
    blocked = [r for r in results if (not r.passed) and r.severity == "block"]
    warned = [r for r in results if (not r.passed) and r.severity == "warn"]

    if blocked:
        decision = PaymentDecision.DISPUTE
    elif warned:
        decision = PaymentDecision.REVIEW_REQUIRED
    else:
        decision = PaymentDecision.AUTO_APPROVE

    need_dispute_justification = decision == PaymentDecision.DISPUTE
    # Contract base passed but agreed_rate disagrees: conflicting signals for analysts / AI
    rate_ok = any(r.rule_id == RATE and r.passed for r in results)
    rate_agreed_bad = any(r.rule_id == RATE_AGREED and not r.passed for r in results)
    rules_conflict = bool(rate_ok and rate_agreed_bad)

    return RuleEngineOutcome(
        decision=decision,
        results=results,
        missing_context=missing_context,
        rules_conflict=rules_conflict,
        need_dispute_justification=need_dispute_justification,
    )