"""Structured invoice view, contract panel, rules, AI, actions."""

from __future__ import annotations

import json
import os

import streamlit as st

from app.schemas.dux import DuxBundle
from db.models import get_connection, get_decision, init_db, set_lifecycle
from services.decision_engine import run_evaluation, run_evaluation_by_invoice_id

st.set_page_config(page_title="Invoice review", layout="wide")
st.title("Invoice review")
st.caption("Ingest DUX JSON, run evaluation, inspect reasoning, record human action.")

SAMPLE = {
    "invoice": {
        "invoice_number": "INV-DEMO-1",
        "carrier_name": "ACME Lines",
        "shipment_id": "SHP-9000",
        "total_amount": "2550.00",
        "line_items": [{"description": "Linehaul", "amount": "2000.00"}],
        "accessorial_charges": [{"code": "LIFTGATE", "amount": "550.00"}],
    },
    "shipment": {
        "shipment_id": "SHP-9000",
        "origin": "Dallas, TX",
        "destination": "Phoenix, AZ",
        "delivery_status": "DELIVERED",
        "agreed_rate": "2000.00",
    },
    "contract": {
        "carrier_name": "ACME Lines",
        "lane": "DAL-PHX",
        "contracted_rate": "2000.00",
        "tolerance_thresholds": {"rate_abs": "50.00", "rate_pct": "0"},
        "accessorial_rules": [
            {"code": "LIFTGATE", "max_amount": "500.00", "allowed": True}
        ],
    },
}

init_db()
tab1, tab2 = st.tabs(["Guided (ingest + evaluate)", "By invoice id"])
with tab1:
    raw = st.text_area("DUX bundle (JSON)", value=json.dumps(SAMPLE, indent=2), height=280)
    c1, c2 = st.columns(2)
    with c1:
        if st.button("Ingest only (POST /ingest)", type="secondary"):
            try:
                b = DuxBundle.model_validate_json(raw)
            except Exception as e:  # noqa: BLE001
                st.error(str(e))
            else:
                st.session_state["last_raw_json"] = raw
                from db.models import ingest_bundle
                conn = get_connection()
                try:
                    iid = ingest_bundle(conn, b)
                finally:
                    conn.close()
                st.session_state["last_invoice_id"] = iid
                st.success(f"Ingested invoice_id={iid}. Run evaluate next.")
    with c2:
        if st.button("Evaluate ingested (uses last id if set)", type="primary"):
            iid = st.session_state.get("last_invoice_id")
            if not iid:
                st.warning("Ingest first or use the **By invoice id** tab.")
            else:
                try:
                    out = run_evaluation_by_invoice_id(int(iid))
                except Exception as e:  # noqa: BLE001
                    st.error(str(e))
                else:
                    st.session_state["last_result"] = out
                    from db.models import load_bundle
                    cc2 = get_connection()
                    try:
                        bb2 = load_bundle(cc2, int(iid))
                    finally:
                        cc2.close()
                    st.session_state["last_raw_json"] = bb2.model_dump_json()
                    st.success("Evaluated")
    if st.button("One-shot: evaluate JSON (no prior ingest)"):
        try:
            b = DuxBundle.model_validate_json(raw)
        except Exception as e:  # noqa: BLE001
            st.error(str(e))
        else:
            try:
                st.session_state["last_raw_json"] = raw
                st.session_state["last_result"] = run_evaluation(b)
            except Exception as e:  # noqa: BLE001
                st.error(str(e))
            else:
                st.success("OK")

with tab2:
    iid_in = st.number_input("invoice_id", min_value=1, value=1, step=1)
    if st.button("Load & evaluate from DB", key="ev2"):
        try:
            st.session_state["last_result"] = run_evaluation_by_invoice_id(int(iid_in))
            st.session_state["last_invoice_id"] = int(iid_in)
            from db.models import get_connection, load_bundle
            cc = get_connection()
            try:
                bb = load_bundle(cc, int(iid_in))
            finally:
                cc.close()
            st.session_state["last_raw_json"] = bb.model_dump_json()
        except Exception as e:  # noqa: BLE001
            st.error(str(e))

res = st.session_state.get("last_result")
if res:
    st.subheader("Structured DUX vs contract (comparison)")
    try:
        b = DuxBundle.model_validate_json(st.session_state.get("last_raw_json", "{}"))
    except Exception:  # noqa: BLE001
        b = None
    if b and b.contract:
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**Invoice (DUX)**")
            st.write("Number:", b.invoice.invoice_number, "· Carrier:", b.invoice.carrier_name)
            st.write("Total:", str(b.invoice.total_amount))
            st.dataframe(
                [{"line": li.description, "amount": str(li.amount)} for li in b.invoice.line_items],
                hide_index=True,
                use_container_width=True,
            )
            st.write("Accessorials:", [f"{a.code}: {a.amount}" for a in b.invoice.accessorial_charges])
        with c2:
            st.markdown("**Contract (DUX)**")
            st.write("Carrier:", b.contract.carrier_name, "· Lane:", b.contract.lane or "—")
            st.write("Contracted rate:", str(b.contract.contracted_rate))
            st.write("Tolerance:", b.contract.tolerance_thresholds)
            st.write(
                "Accessorial rules:",
                [f"{r.code} max={r.max_amount}" for r in b.contract.accessorial_rules],
            )
    st.subheader("Rule engine (primary)")
    st.json(res.get("rule_engine", {}))
    st.subheader("AI reasoning (strict JSON; engine decision is authoritative)")
    st.json(res.get("ai_reasoning", {}))
    st.subheader("Persistence")
    st.json(res.get("persistence", {}))
    st.caption(f"Server timing: {res.get('elapsed_ms', '—')} ms (local engine; add LLM only when configured)")

iid = st.session_state.get("last_invoice_id")
if iid:
    st.subheader("Human actions (system of record)")
    a1, a2, a3 = st.columns(3)
    conn = get_connection()
    try:
        d = get_decision(conn, int(iid))
    finally:
        conn.close()
    with a1:
        if st.button("Approve"):
            c = get_connection()
            try:
                set_lifecycle(c, int(iid), "APPROVED", "APPROVE")
            finally:
                c.close()
            st.toast("Recorded APPROVED")
    with a2:
        if st.button("Dispute"):
            c = get_connection()
            try:
                set_lifecycle(c, int(iid), "DISPUTED", "DISPUTE")
            finally:
                c.close()
            st.toast("Recorded DISPUTED")
    with a3:
        if st.button("Request review"):
            c = get_connection()
            try:
                set_lifecycle(c, int(iid), "REVIEW_REQUESTED", "REVIEW")
            finally:
                c.close()
            st.toast("Recorded REVIEW_REQUESTED")
    if d:
        st.caption("Latest stored decision row (DB)")
        st.json(d)

st.caption(f"DB: `{os.getenv('FREIGHTPAY_SQLITE_PATH', 'data/freightpay.db')}`")
