"""Decision dashboard: queue, status filters, risk overview."""

from __future__ import annotations

import os

import streamlit as st

from db.models import get_connection, init_db, list_invoices

st.set_page_config(page_title="Dashboard", layout="wide")
st.title("Decision dashboard")
st.caption("Deterministic rules first; AI explains. All rows are reproducible from stored DUX + code version.")

init_db()
c = get_connection()
try:
    all_rows = list_invoices(c, status=None)
finally:
    c.close()

f1, f2 = st.columns(2)
with f1:
    filt = st.selectbox(
        "Status filter",
        ("All", "Approved (engine)", "Review", "Dispute"),
        index=0,
    )
with f2:
    st.metric("Invoices in store", len(all_rows))

if filt == "Approved (engine)":
    c2 = get_connection()
    try:
        rows = list_invoices(c2, status="APPROVED")
    finally:
        c2.close()
elif filt == "Review":
    c2 = get_connection()
    try:
        rows = list_invoices(c2, status="REVIEW")
    finally:
        c2.close()
elif filt == "Dispute":
    c2 = get_connection()
    try:
        rows = list_invoices(c2, status="DISPUTE")
    finally:
        c2.close()
else:
    rows = all_rows

if not rows:
    st.info("No invoices yet. Ingest via API `POST /ingest` or use **Invoice review** to load a sample.")
else:
    risks = [r.get("risk_score") or 0 for r in rows if r.get("risk_score") is not None]
    if risks:
        st.metric("Avg risk score (last row / invoice)", sum(risks) / max(len(risks), 1))
    for r in rows[:100]:
        d = r.get("engine_decision") or "—"
        st.write(
            f"**#{r['id']}** `{r.get('invoice_number')}` · {r.get('carrier_name') or ''} · "
            f"decision: `{d}` · risk: {r.get('risk_score', '—')}"
        )

st.divider()
st.caption(f"SQLite: `{os.getenv('FREIGHTPAY_SQLITE_PATH', 'data/freightpay.db')}`")
