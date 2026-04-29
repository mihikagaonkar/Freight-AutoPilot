"""
SQLite system of record: connection, schema, ingest, evaluation persistence, queries.
DUX = perception; this module = financial decision state + audit lineage.
"""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.core.decisions import PaymentDecision
from app.schemas.ai import AiReasoningOutput
from app.schemas.dux import DuxBundle

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "freightpay.db"

SOURCE_RULE = "RULE_ENGINE"
SOURCE_AI = "AI"
SOURCE_SYSTEM = "SYSTEM"
SOURCE_HUMAN = "HUMAN"


def get_connection() -> sqlite3.Connection:
    path = os.getenv("FREIGHTPAY_SQLITE_PATH", str(DEFAULT_DB))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def _dumps(obj: Any) -> str:
    return json.dumps(obj, default=lambda o: str(o) if isinstance(o, Decimal) else o)


def _migrate(c: sqlite3.Connection) -> None:
    for col, default in [
        ("lifecycle_status", "'INGESTED'"),
        ("ingested_at", "NULL"),
    ]:
        try:
            c.execute(f"ALTER TABLE invoices ADD COLUMN {col} TEXT DEFAULT {default}")
        except sqlite3.OperationalError:
            pass
    c.commit()


def init_db(conn: sqlite3.Connection | None = None) -> None:
    own = conn is None
    c = conn or get_connection()
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS shipments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shipment_id TEXT NOT NULL UNIQUE,
            origin TEXT,
            destination TEXT,
            delivery_status TEXT,
            agreed_rate TEXT
        );
        CREATE TABLE IF NOT EXISTS contracts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            carrier_name TEXT NOT NULL,
            lane TEXT,
            contracted_rate TEXT NOT NULL,
            tolerance_thresholds TEXT NOT NULL DEFAULT '{}',
            raw_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_number TEXT NOT NULL,
            shipment_id TEXT,
            carrier_name TEXT NOT NULL,
            total_amount TEXT NOT NULL,
            raw_json TEXT NOT NULL,
            lifecycle_status TEXT DEFAULT 'INGESTED',
            ingested_at TEXT,
            UNIQUE (invoice_number, carrier_name)
        );
        CREATE TABLE IF NOT EXISTS payment_decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id INTEGER NOT NULL,
            decision TEXT NOT NULL,
            risk_score INTEGER NOT NULL,
            confidence_score TEXT NOT NULL,
            explanation TEXT NOT NULL,
            created_at TEXT NOT NULL,
            engine_decision_json TEXT,
            ai_reasoning_json TEXT,
            FOREIGN KEY (invoice_id) REFERENCES invoices (id)
        );
        CREATE TABLE IF NOT EXISTS audit_log (
            id TEXT PRIMARY KEY,
            invoice_id INTEGER,
            step_name TEXT NOT NULL,
            input_json TEXT,
            output_json TEXT NOT NULL,
            source TEXT NOT NULL,
            timestamp TEXT NOT NULL
        );
        """
    )
    c.commit()
    _migrate(c)
    # Add columns to payment_decisions if missing
    for col in ("engine_decision_json", "ai_reasoning_json"):
        try:
            c.execute(f"ALTER TABLE payment_decisions ADD COLUMN {col} TEXT")
        except sqlite3.OperationalError:
            pass
    c.commit()
    if own:
        c.close()


def risk_and_confidence(decision: PaymentDecision) -> tuple[int, str]:
    if decision == PaymentDecision.DISPUTE:
        return 85, "0.9"
    if decision == PaymentDecision.REVIEW_REQUIRED:
        return 45, "0.65"
    return 8, "0.98"


def _append_audit(
    conn: sqlite3.Connection,
    invoice_id: int,
    step_name: str,
    input_j: Any,
    output_j: Any,
    source: str,
) -> None:
    conn.execute(
        """
        INSERT INTO audit_log (id, invoice_id, step_name, input_json, output_json, source, timestamp)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            str(uuid.uuid4()),
            invoice_id,
            step_name,
            _dumps(input_j) if input_j is not None else None,
            _dumps(output_j),
            source,
            datetime.now(timezone.utc).isoformat(),
        ),
    )


def ingest_bundle(conn: sqlite3.Connection, bundle: DuxBundle) -> int:
    """Store DUX payload; does not run the engine. Returns invoice row id."""
    init_db(conn)
    bundle_dict = bundle.model_dump(mode="json")
    inv = bundle.invoice
    c = conn
    c.execute("BEGIN")
    try:
        if bundle.shipment:
            sh = bundle.shipment
            ar = str(sh.agreed_rate) if sh.agreed_rate is not None else None
            c.execute(
                """
                INSERT INTO shipments (shipment_id, origin, destination, delivery_status, agreed_rate)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(shipment_id) DO UPDATE SET
                    origin=excluded.origin,
                    destination=excluded.destination,
                    delivery_status=excluded.delivery_status,
                    agreed_rate=excluded.agreed_rate
                """,
                (sh.shipment_id, sh.origin, sh.destination, sh.delivery_status, ar),
            )
        if bundle.contract:
            co = bundle.contract
            c.execute(
                """
                INSERT INTO contracts (carrier_name, lane, contracted_rate, tolerance_thresholds, raw_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    co.carrier_name,
                    co.lane,
                    str(co.contracted_rate),
                    _dumps(co.tolerance_thresholds),
                    _dumps(co.model_dump(mode="json")),
                ),
            )
        now = datetime.now(timezone.utc).isoformat()
        r0 = c.execute(
            "SELECT id FROM invoices WHERE invoice_number = ? AND carrier_name = ?",
            (inv.invoice_number, inv.carrier_name),
        ).fetchone()
        if r0:
            iid = int(r0[0])
            c.execute(
                "UPDATE invoices SET raw_json = ?, total_amount = ?, shipment_id = ?, ingested_at = ?, lifecycle_status = 'INGESTED' WHERE id = ?",
                (
                    _dumps(bundle_dict),
                    str(inv.total_amount),
                    inv.shipment_id,
                    now,
                    iid,
                ),
            )
        else:
            c.execute(
                """
                INSERT INTO invoices (invoice_number, shipment_id, carrier_name, total_amount, raw_json, lifecycle_status, ingested_at)
                VALUES (?, ?, ?, ?, ?, 'INGESTED', ?)
                """,
                (
                    inv.invoice_number,
                    inv.shipment_id,
                    inv.carrier_name,
                    str(inv.total_amount),
                    _dumps(bundle_dict),
                    now,
                ),
            )
            iid = int(c.execute("SELECT last_insert_rowid()").fetchone()[0])
        _append_audit(
            c,
            iid,
            "INGEST",
            None,
            {"dux": bundle_dict, "invoice_id": iid},
            SOURCE_SYSTEM,
        )
        c.commit()
    except Exception:  # noqa: BLE001
        c.rollback()
        raise
    return iid


def load_bundle(conn: sqlite3.Connection, invoice_id: int) -> DuxBundle:
    r = conn.execute("SELECT raw_json FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    if not r:
        raise ValueError(f"Unknown invoice_id {invoice_id}")
    data = json.loads(r[0])
    return DuxBundle.model_validate(data)


def persist_run(
    bundle: DuxBundle,
    bundle_dict: dict[str, Any],
    engine_decision: PaymentDecision,
    risk_score: int,
    confidence: str,
    explanation: str,
    audit_steps: list[dict[str, Any]],
    ai_out: AiReasoningOutput,
    conn: sqlite3.Connection,
    existing_invoice_id: int | None = None,
) -> dict[str, Any]:
    inv = bundle.invoice
    from_ingest = existing_invoice_id is not None
    c = conn
    c.execute("BEGIN")
    try:
        if bundle.shipment:
            sh = bundle.shipment
            ar = str(sh.agreed_rate) if sh.agreed_rate is not None else None
            c.execute(
                """
                INSERT INTO shipments (shipment_id, origin, destination, delivery_status, agreed_rate)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(shipment_id) DO UPDATE SET
                    origin=excluded.origin,
                    destination=excluded.destination,
                    delivery_status=excluded.delivery_status,
                    agreed_rate=excluded.agreed_rate
                """,
                (sh.shipment_id, sh.origin, sh.destination, sh.delivery_status, ar),
            )
        if bundle.contract:
            co = bundle.contract
            c.execute(
                """
                INSERT INTO contracts (carrier_name, lane, contracted_rate, tolerance_thresholds, raw_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    co.carrier_name,
                    co.lane,
                    str(co.contracted_rate),
                    _dumps(co.tolerance_thresholds),
                    _dumps(co.model_dump(mode="json")),
                ),
            )
        if from_ingest and existing_invoice_id is not None:
            c.execute(
                """
                UPDATE invoices
                SET raw_json = ?, total_amount = ?, shipment_id = ?, carrier_name = ?, invoice_number = ?,
                    lifecycle_status = 'EVALUATED'
                WHERE id = ?
                """,
                (
                    _dumps(bundle_dict),
                    str(inv.total_amount),
                    inv.shipment_id,
                    inv.carrier_name,
                    inv.invoice_number,
                    existing_invoice_id,
                ),
            )
            iid = int(existing_invoice_id)
        else:
            now = datetime.now(timezone.utc).isoformat()
            c.execute(
                """
                INSERT INTO invoices (invoice_number, shipment_id, carrier_name, total_amount, raw_json, lifecycle_status, ingested_at)
                VALUES (?, ?, ?, ?, ?, 'EVALUATED', ?)
                """,
                (
                    inv.invoice_number,
                    inv.shipment_id,
                    inv.carrier_name,
                    str(inv.total_amount),
                    _dumps(bundle_dict),
                    now,
                ),
            )
            iid = int(c.execute("SELECT last_insert_rowid()").fetchone()[0])
        c.execute(
            """
            INSERT INTO payment_decisions (invoice_id, decision, risk_score, confidence_score, explanation, created_at, engine_decision_json, ai_reasoning_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                iid,
                engine_decision.value
                if hasattr(engine_decision, "value")
                else str(engine_decision),
                risk_score,
                confidence,
                explanation,
                datetime.now(timezone.utc).isoformat(),
                _dumps(
                    {
                        "decision": engine_decision.value
                        if hasattr(engine_decision, "value")
                        else str(engine_decision),
                    }
                ),
                _dumps(ai_out.model_dump()),
            ),
        )
        pdid = int(c.execute("SELECT last_insert_rowid()").fetchone()[0])
        for s in audit_steps:
            _append_audit(c, iid, s.get("rule_id", "RULE"), s, s, SOURCE_RULE)
        _append_audit(
            c, iid, "AI_REASONING", {"engine": str(engine_decision.value)}, ai_out.model_dump(), SOURCE_AI
        )
        _append_audit(
            c,
            iid,
            "SYSTEM_COMPLETE",
            {"from_ingest": from_ingest},
            {"payment_decision_id": pdid},
            SOURCE_SYSTEM,
        )
        c.commit()
    except Exception:  # noqa: BLE001
        c.rollback()
        raise
    return {
        "invoice_id": iid,
        "payment_decision_id": pdid,
        "from_existing_ingest": from_ingest,
    }


def list_invoices(
    conn: sqlite3.Connection,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """status filter: APPROVED | REVIEW | DISPUTE (maps engine decision) or lifecycle."""
    init_db(conn)
    q = """
    SELECT i.id, i.invoice_number, i.carrier_name, i.shipment_id, i.total_amount, i.lifecycle_status, i.raw_json,
           pd.decision as engine_decision, pd.risk_score, pd.explanation, pd.id as decision_row_id, pd.created_at
    FROM invoices i
    LEFT JOIN payment_decisions pd ON pd.id = (
        SELECT id FROM payment_decisions x WHERE x.invoice_id = i.id ORDER BY x.id DESC LIMIT 1
    )
    """
    if status:
        st = status.upper()
        if st in ("APPROVED", "AUTO"):
            q += " WHERE (pd.decision = 'AUTO_APPROVE' OR pd.decision IS NULL) "
        elif st in ("REVIEW",):
            q += " WHERE pd.decision = 'REVIEW_REQUIRED' "
        elif st in ("DISPUTE",):
            q += " WHERE pd.decision = 'DISPUTE' "
    q += " ORDER BY i.id DESC"
    out = []
    for row in conn.execute(q).fetchall():
        d = dict(row)
        d["raw_json_parsed"] = json.loads(d["raw_json"])
        out.append(d)
    return out


def get_decision(
    conn: sqlite3.Connection, invoice_id: int
) -> dict[str, Any] | None:
    r = conn.execute(
        """
        SELECT * FROM payment_decisions
        WHERE invoice_id = ? ORDER BY id DESC LIMIT 1
        """,
        (invoice_id,),
    ).fetchone()
    if not r:
        return None
    row = dict(r)
    if row.get("engine_decision_json"):
        try:
            row["engine_decision_parsed"] = json.loads(row["engine_decision_json"])
        except json.JSONDecodeError:  # noqa: PERF203
            row["engine_decision_parsed"] = None
    if row.get("ai_reasoning_json"):
        try:
            row["ai_reasoning_parsed"] = json.loads(row["ai_reasoning_json"])
        except json.JSONDecodeError:  # noqa: PERF203
            row["ai_reasoning_parsed"] = None
    return row


def get_audit_trail(conn: sqlite3.Connection, invoice_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM audit_log WHERE invoice_id = ? ORDER BY timestamp ASC, step_name",
        (invoice_id,),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        try:
            d["output_parsed"] = json.loads(d["output_json"])
        except json.JSONDecodeError:  # noqa: PERF203
            d["output_parsed"] = d["output_json"]
        if d.get("input_json"):
            try:
                d["input_parsed"] = json.loads(d["input_json"])
            except (json.JSONDecodeError, TypeError):
                d["input_parsed"] = d["input_json"]
        out.append(d)
    return out


def duplicate_flags(
    conn: sqlite3.Connection,
    invoice_number: str,
    carrier_name: str,
    shipment_id: str | None,
    total: Decimal,
    exclude_invoice_id: int | None,
) -> tuple[bool, str]:
    """
    Returns (is_duplicate, detail). Excludes `exclude_invoice_id` (same row re-evaluation).
    """
    ex = int(exclude_invoice_id) if exclude_invoice_id is not None else -1
    r = conn.execute(
        """
        SELECT id FROM invoices
        WHERE invoice_number = ? AND carrier_name = ?
        AND ( ? < 0 OR id != ? )
        """,
        (invoice_number, carrier_name, ex, ex),
    ).fetchone()
    if r:
        return True, f"Existing row id={r[0]} with same invoice_number and carrier_name."

    if not shipment_id:
        return False, "No shipment_id on invoice; shipment-based duplicate not evaluated."

    ex2 = ex
    rows = conn.execute(
        """
        SELECT id, total_amount, invoice_number
        FROM invoices
        WHERE shipment_id = ? AND carrier_name = ?
        AND ( ? < 0 OR id != ?)
        """,
        (shipment_id, carrier_name, ex2, ex2),
    ).fetchall()
    t0 = total
    for row in rows:
        try:
            t1 = Decimal(str(row[1]))
        except Exception:  # noqa: BLE001
            continue
        diff = abs(t0 - t1)
        mag = max(abs(t0), abs(t1), Decimal("0.01"))
        rel = diff / mag
        if rel <= Decimal("0.01") or diff <= Decimal("1.0"):
            return (
                True,
                f"Similar total to invoice id={row[0]} on same shipment_id and carrier ("
                f"this={t0}, other={t1}, invoice_number other={row[2]}).",
            )
    return False, "No number/carrier or shipment+amount duplicate pattern matched."


def set_lifecycle(
    conn: sqlite3.Connection,
    invoice_id: int,
    status: str,
    action_label: str,
) -> None:
    """APPROVED | DISPUTED | REVIEW_REQUESTED — human or API actions."""
    now = datetime.now(timezone.utc).isoformat()
    c = conn
    c.execute("BEGIN")
    try:
        c.execute(
            "UPDATE invoices SET lifecycle_status = ? WHERE id = ?",
            (status, invoice_id),
        )
        _append_audit(
            c,
            invoice_id,
            f"HUMAN_{action_label}",
            None,
            {"lifecycle_status": status, "at": now},
            SOURCE_HUMAN,
        )
        c.commit()
    except Exception:  # noqa: BLE001
        c.rollback()
        raise