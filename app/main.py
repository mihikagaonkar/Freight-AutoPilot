"""FastAPI — ingest, evaluate, decisions, audit, human actions. DUX = perception; this API = control."""



from __future__ import annotations



from fastapi import FastAPI, HTTPException

from pydantic import BaseModel, Field



from app.schemas.dux import DuxBundle

from db.models import (

    get_connection,

    get_audit_trail,

    get_decision,

    init_db,

    ingest_bundle,

    set_lifecycle,

)

from services.decision_engine import run_evaluation, run_evaluation_by_invoice_id



app = FastAPI(

    title="FreightPay Autopilot",

    description="DUX extracts. This system decides. Financial control plane for freight AP.",

    version="0.2.0",

)





class IngestResponse(BaseModel):

    invoice_id: int

    message: str = "ingested"





class EvaluateResponse(BaseModel):

    result: dict = Field(..., description="Engine + AI + persistence")





@app.on_event("startup")

def _startup() -> None:

    init_db()





@app.get("/health")

def health() -> dict[str, str]:

    return {"status": "ok"}





@app.post("/ingest", response_model=IngestResponse)

def ingest(body: DuxBundle) -> IngestResponse:

    try:

        c = get_connection()

        try:

            iid = ingest_bundle(c, body)

        finally:

            c.close()

        return IngestResponse(invoice_id=iid)

    except Exception as e:  # noqa: BLE001

        raise HTTPException(status_code=400, detail=str(e)) from e





@app.post("/evaluate/{invoice_id}", response_model=EvaluateResponse)

def evaluate_by_id(invoice_id: int) -> EvaluateResponse:

    try:

        out = run_evaluation_by_invoice_id(invoice_id)

        return EvaluateResponse(result=out)

    except ValueError as e:

        raise HTTPException(status_code=404, detail=str(e)) from e

    except Exception as e:  # noqa: BLE001

        raise HTTPException(status_code=400, detail=str(e)) from e





@app.post("/v1/evaluate", response_model=EvaluateResponse)

def evaluate_inline(body: DuxBundle) -> EvaluateResponse:

    """Legacy: one-shot evaluate without prior ingest (creates invoice row as EVALUATED)."""

    try:

        out = run_evaluation(body, existing_invoice_id=None)

        return EvaluateResponse(result=out)

    except Exception as e:  # noqa: BLE001

        raise HTTPException(status_code=400, detail=str(e)) from e





@app.get("/decision/{invoice_id}")

def get_decision_endpoint(invoice_id: int) -> dict:

    c = get_connection()

    try:

        d = get_decision(c, invoice_id)

    finally:

        c.close()

    if not d:

        raise HTTPException(status_code=404, detail="No decision for this invoice_id")

    return d





@app.get("/audit/{invoice_id}")

def get_audit_endpoint(invoice_id: int) -> list[dict]:

    c = get_connection()

    try:

        rows = get_audit_trail(c, invoice_id)

    finally:

        c.close()

    return rows





@app.post("/approve/{invoice_id}")

def approve(invoice_id: int) -> dict:

    c = get_connection()

    try:

        set_lifecycle(c, invoice_id, "APPROVED", "APPROVE")

    finally:

        c.close()

    return {"invoice_id": invoice_id, "status": "APPROVED"}





@app.post("/dispute/{invoice_id}")

def dispute(invoice_id: int) -> dict:

    c = get_connection()

    try:

        set_lifecycle(c, invoice_id, "DISPUTED", "DISPUTE")

    finally:

        c.close()

    return {"invoice_id": invoice_id, "status": "DISPUTED"}





@app.post("/review/{invoice_id}")

def review(invoice_id: int) -> dict:

    c = get_connection()

    try:

        set_lifecycle(c, invoice_id, "REVIEW_REQUESTED", "REVIEW")

    finally:

        c.close()

    return {"invoice_id": invoice_id, "status": "REVIEW_REQUESTED"}


