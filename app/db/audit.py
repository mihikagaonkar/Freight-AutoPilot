"""Legacy import path; canonical implementation is `db.models`."""

from db.models import (  # noqa: F401
    get_audit_trail,
    get_connection,
    get_decision,
    init_db,
    ingest_bundle,
    list_invoices,
    load_bundle,
    persist_run,
    risk_and_confidence,
    set_lifecycle,
)
