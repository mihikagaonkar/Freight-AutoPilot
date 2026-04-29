"""
FreightPay Autopilot — Streamlit entry.
DUX = perception (documents). Autopilot = financial decision + audit.

Run from repo root: streamlit run app.py
"""

import streamlit as st

st.set_page_config(
    page_title="FreightPay Autopilot",
    page_icon=None,
    layout="wide",
    initial_sidebar_state="expanded",
)

st.title("FreightPay Autopilot")
st.caption(
    "DUX understands documents; this product controls **whether and how** to pay — with a full audit trail."
)
st.markdown(
    """
Use the sidebar to open:
- **Dashboard** — queue, filters, risk overview  
- **Invoice review** — DUX payload, contract compare, rules, AI, actions  
- **Audit explorer** — step-by-step lineage (rules + AI + human)  
"""
)
