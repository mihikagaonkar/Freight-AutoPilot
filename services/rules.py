"""
Deterministic rule engine (5 rules) — primary system of record. AI is secondary.
1. CONTRACT_RATE_VALIDATION
2. SHIPMENT_VALIDATION
3. DUPLICATE_DETECTION
4. ACCESSORIAL_VALIDATION
5. ARITHMETIC_VALIDATION
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
import os
import sqlite3

from app.core.decisions import PaymentDecision
from app.schemas.dux import DuxBundle
from db.models import duplicate_flags
from services.linking import EntityLink

R1 = "CONTRACT_RATE_VALIDATION"
R2 = "SHIPMENT_VALIDATION"
R3 = "DUPLICATE_DETECTION"
R4 = "ACCESSORIAL_VALIDATION"
R5 = "ARITHMETIC_VALIDATION"


@dataclass
class RuleResult:
    rule_id: str
    passed: bool
    detail: str
    severity: str
    is_major: bool = True


@dataclass
class RuleEngineOutcome:
    decision: PaymentDecision
    results: list[RuleResult] = field(default_factory=list)
    missing_context: bool = False
    rules_conflict: bool = False


def _line_sum(inv) -> Decimal:
    s = sum((li.amount for li in inv.line_items), start=Decimal("0"))
    s += sum((a.amount for a in inv.accessorial_charges), start=Decimal("0"))
    return s


def _base_freight(inv) -> Decimal:
    return sum((li.amount for li in inv.line_items), start=Decimal("0"))


def _review_discrepancy_usd(contract) -> Decimal:
    """
    Monetary gap at or below which a rate/accessorial breach is severity ``warn``
    (REVIEW_REQUIRED) instead of ``block`` (DISPUTE).

    Uses ``contract.tolerance_thresholds.rate_abs`` when set and positive; otherwise
    ``FREIGHTPAY_REVIEW_MAX_DISCREPANCY_USD`` (default 50).
    """
    raw = os.getenv("FREIGHTPAY_REVIEW_MAX_DISCREPANCY_USD", "50")
    try:
        env_cap = Decimal(str(raw))
    except Exception:  # noqa: BLE001
        env_cap = Decimal("50")
    if env_cap < 0:
        env_cap = Decimal("0")
    if contract is None:
        return env_cap if env_cap > 0 else Decimal("50")
    th = contract.tolerance_thresholds
    try:
        ra = Decimal(str(th.get("rate_abs", "0") or "0"))
    except Exception:  # noqa: BLE001
        ra = Decimal("0")
    if ra > 0:
        return max(ra, Decimal("0.01"))
    return env_cap if env_cap > 0 else Decimal("50")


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
    return cap, f"abs={ra} pct={rp} cap={cap}"


def _delivered(status: str) -> bool:
    s = (status or "").strip().upper()
    return s in {"DELIVERED", "COMPLETE", "COMPLETED", "DLD"}


def _rate_block(
    bundle: DuxBundle, link: EntityLink
) -> tuple[bool, str, str]:
    """Returns (passed, detail, worst_severity) with severity in block|warn|info."""
    if not bundle.contract or not bundle.contract.carrier_name:
        return True, "No contract; rate compliance not evaluated.", "info"
    if not link.carrier_match():
        return False, "Invoice carrier does not match contract carrier_name.", "block"
    co = bundle.contract
    inv = bundle.invoice
    base = _base_freight(inv)
    cr = co.contracted_rate
    cap, capd = _tolerance_cap(co)
    adiff = abs(base - cr)
    small = _review_discrepancy_usd(co)
    if adiff <= cap:
        sev: str = "info"
    elif cap > 0 and adiff <= cap * Decimal(2):
        sev = "warn"
    elif cap <= 0 and adiff > 0 and adiff <= small:
        # No (or zero) tolerance band: still route tiny gaps to review, not dispute.
        sev = "warn"
    else:
        sev = "block"
    parts: list[str] = [f"Base {base} vs contract {cr} ({capd})."]
    if bundle.shipment and bundle.shipment.agreed_rate is not None:
        ar = bundle.shipment.agreed_rate
        dr = abs(base - ar)
        if dr > cap:
            if dr <= small:
                sev2 = "warn"
            else:
                sev2 = "block" if dr > cap * Decimal(2) else "warn"
            if sev2 == "block":
                sev = "block"
            elif sev2 == "warn" and sev == "info":
                sev = "warn"
            parts.append(
                f"Base {base} vs agreed_rate {ar} exceeds tolerance {capd}."
            )
    passed = sev == "info"
    return passed, " ".join(parts), sev


def evaluate_rules(
    bundle: DuxBundle,
    link: EntityLink,
    conn: sqlite3.Connection | None = None,
    exclude_invoice_id: int | None = None,
) -> RuleEngineOutcome:
    inv = bundle.invoice
    results: list[RuleResult] = []
    missing_context = not bundle.contract or not bundle.shipment

    # R5: Arithmetic
    computed = _line_sum(inv)
    if inv.total_amount != computed:
        results.append(
            RuleResult(
                R5, False, f"Sum of lines+accessorials {computed} != total {inv.total_amount}.", "block"
            )
        )
    else:
        results.append(
            RuleResult(
                R5, True, "Total equals line items plus accessorial charges.", "info"
            )
        )

    # R3: Duplicates
    if conn is not None:
        dup, msg = duplicate_flags(
            conn, inv.invoice_number, inv.carrier_name, inv.shipment_id, inv.total_amount, exclude_invoice_id
        )
        results.append(
            RuleResult(R3, not dup, msg, "block" if dup else "info")
        )
    else:
        results.append(RuleResult(R3, True, "No DB; duplicate check skipped.", "info"))

    # R1: Contract / rate
    p1, d1, wsev = _rate_block(bundle, link)
    results.append(RuleResult(R1, p1, d1, wsev if not p1 else "info"))
    r1_agreed_tension = (not p1) and ("agreed_rate" in d1)

    # R2: Shipment exists + delivered
    if not bundle.shipment:
        results.append(
            RuleResult(
                R2, False, "Shipment is required: must exist and be marked delivered.", "block"
            )
        )
    elif inv.shipment_id and bundle.shipment.shipment_id and not link.shipment_ids_aligned():
        results.append(
            RuleResult(
                R2,
                False,
                "Invoice shipment_id does not match shipment.shipment_id.",
                "block",
            )
        )
    elif not _delivered(bundle.shipment.delivery_status):
        results.append(
            RuleResult(
                R2,
                False,
                f"Not delivered: status {bundle.shipment.delivery_status!r} (expected completed delivery).",
                "block",
            )
        )
    else:
        results.append(
            RuleResult(
                R2, True, "Shipment linked and delivery_status is complete.", "info"
            )
        )

    # R4: Accessorials
    a_rules = bundle.contract.accessorial_rules if bundle.contract else []
    if not inv.accessorial_charges:
        results.append(RuleResult(R4, True, "No accessorial charges on invoice.", "info"))
    elif not bundle.contract:
        results.append(
            RuleResult(
                R4, False, "Accessorials on invoice; contract is required to validate allow-list.", "block"
            )
        )
    elif a_rules:
        by_code = {r.code: r for r in a_rules}
        issues: list[tuple[str, str]] = []
        small_usd = _review_discrepancy_usd(bundle.contract)
        for acc in inv.accessorial_charges:
            aru = by_code.get(acc.code)
            if aru is None or not aru.allowed:
                issues.append((f"{acc.code} not in contract or not allowed", "block"))
            elif aru.max_amount is not None and acc.amount > aru.max_amount:
                over = acc.amount - aru.max_amount
                if over <= small_usd:
                    issues.append(
                        (
                            f"{acc.code} {acc.amount} over max {aru.max_amount} "
                            f"(excess {over}; within review threshold {small_usd})",
                            "warn",
                        )
                    )
                else:
                    issues.append((f"{acc.code} {acc.amount} over max {aru.max_amount}", "block"))
        if issues:
            msgs = [m for m, _ in issues]
            worst = "block" if any(s == "block" for _, s in issues) else "warn"
            results.append(RuleResult(R4, False, "; ".join(msgs), worst))
        else:
            results.append(
                RuleResult(
                    R4, True, "All accessorials explicitly allowed and within caps.", "info"
                )
            )
    else:
        results.append(
            RuleResult(
                R4, True, "No accessorial_rules; validation skipped (contract without rules).", "warn"
            )
        )

    blocked = [r for r in results if not r.passed and r.severity == "block"]
    warn2 = [r for r in results if not r.passed and r.severity == "warn"]
    if blocked:
        dec = PaymentDecision.DISPUTE
    elif warn2:
        dec = PaymentDecision.REVIEW_REQUIRED
    else:
        dec = PaymentDecision.AUTO_APPROVE

    rules_conflict = bool(r1_agreed_tension)

    return RuleEngineOutcome(
        decision=dec, results=results, missing_context=missing_context, rules_conflict=bool(rules_conflict)
    )
