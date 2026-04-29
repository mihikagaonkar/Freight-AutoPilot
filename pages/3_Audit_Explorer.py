"""Step-by-step audit: rules, AI, system, human — full lineage."""

from __future__ import annotations

import os

import streamlit as st

from db.models import get_audit_trail, get_connection, init_db

st.set_page_config(page_title="Audit explorer", layout="wide")
st.title("Audit explorer")
st.caption("Every step is append-only style: rules (deterministic), AI (strict JSON), human actions.")

init_db()
iid = st.number_input("invoice_id", min_value=1, value=1, step=1)
if st.button("Load trail"):
    c = get_connection()
    try:
        trail = get_audit_trail(c, int(iid))
    finally:
        c.close()
    if not trail:
        st.warning("No audit rows for this id (ingest/evaluate first).")
    else:
        for i, step in enumerate(trail, 1):
            st.markdown(f"### Step {i}: `{step.get('step_name')}` — source **{step.get('source')}**")
            st.caption(step.get("timestamp", ""))
            st.json(step.get("output_parsed", step.get("output_json")))

st.caption(f"SQLite: `{os.getenv('FREIGHTPAY_SQLITE_PATH', 'data/freightpay.db')}` — table `audit_log`")
