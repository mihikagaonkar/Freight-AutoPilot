# FreightPay Autopilot

**FreightPay Autopilot** is a **decision and audit system** for freight accounts payable. It sits **after** document understanding: it does not perform OCR, PDF parsing, or field extraction. Those responsibilities belong to an upstream system (e.g. Loop’s **DUX** model). This project **ingests structured JSON** that DUX (or any compatible pipeline) would produce, then:

- runs a **deterministic rule engine** (primary system of record),
- optionally calls an **LLM** only for explanation and structured narrative (secondary),
- **persists** invoices, decisions, and a full **step-by-step audit trail** in SQLite,
- exposes a **FastAPI** service and a **Streamlit** operator UI.

**Positioning:** *DUX = perception (what the document says). FreightPay Autopilot = control (what we do with money: approve, review, dispute, and prove why).*

---

## What this project does (and does not do)

| In scope | Out of scope |
|----------|----------------|
| Validate structured **invoice / shipment / contract** payloads | OCR, layout analysis, or extraction from PDFs/images |
| Enforce business rules (rates, delivery, duplicates, accessorials, math) | Carrier EDI, TMS, or accounting system integrations (you can add them) |
| Produce `AUTO_APPROVE` / `REVIEW_REQUIRED` / `DISPUTE` with explainable steps | Letting the LLM override the engine’s decision |
| Store decisions and **immutable-style** audit entries | Cloud HA, multi-tenant auth (demo is local-first) |

---

## Architecture (high level)

```mermaid
flowchart LR
  DUX[DUX or similar - structured JSON]
  API[FastAPI]
  ENG[services - rule engine + decision engine]
  AI[services/ai_reasoner - optional Groq LLM]
  DB[(SQLite db/models)]
  UI[Streamlit app.py + pages]
  DUX --> API
  API --> ENG
  ENG --> DB
  ENG --> AI
  DB --> API
  UI --> ENG
  UI --> DB
```

1. **Ingest** — store a DUX-shaped bundle in SQLite (`invoices.raw_json`, status `INGESTED`).
2. **Evaluate** — load the bundle, run five deterministic rules, optionally enrich with AI JSON, write `payment_decisions` and `audit_log`.
3. **Human actions** — `approve` / `dispute` / `review` update lifecycle and append human-audit rows.
4. **Streamlit** — browse the queue, inspect a single invoice, and walk the audit trail.

---

## Repository layout and what each part is for

### Top level

| File / folder | Purpose |
|---------------|---------|
| `app.py` | **Streamlit entry point.** Home page: title, positioning text, and navigation to multipage apps (sidebar). |
| `pages/` | **Streamlit multipage UI** (numbered order in sidebar). |
| `pages/1_Dashboard.py` | Invoice list, status filter (approved / review / dispute), simple risk view. |
| `pages/2_Invoice_Review.py` | Paste or load DUX JSON, **ingest** / **evaluate**, structured **invoice vs contract** comparison, rule + AI output, **Approve / Dispute / Request review** buttons. |
| `pages/3_Audit_Explorer.py` | Per-`invoice_id` **step-by-step audit trail** (`audit_log` rows: rules, AI, system, human). |
| `services/` | **Canonical business logic** used by the API and Streamlit: rules, decision engine, AI reasoner, entity linking. |
| `db/models.py` | **SQLite system of record:** connection, schema, migrations, ingest, evaluation persistence, queries, duplicate detection helpers, human lifecycle updates. |
| `db/__init__.py` | Package marker (minimal). |
| `smoke_eval.py` | **Quick script** to run one evaluation against an isolated DB file; useful for CI or sanity checks. |
| `requirements.txt` | Python dependencies (FastAPI, Uvicorn, Pydantic, Streamlit, httpx, OpenAI SDK used against Groq’s compatible API). |
| `LICENSE` | License (MIT per your repo). |
| `.env.example` | Template for all environment variables (copy to `.env` and fill in secrets). |
| `.gitignore` | Ignores venv, `__pycache__`, `data/`, `*.db`, etc. |
| `data/` | **Default SQLite path** (created at runtime): `data/freightpay.db` unless overridden. |

### `app/` — API package, schemas, and legacy shims

| File / folder | Purpose |
|---------------|---------|
| `app/main.py` | **FastAPI application:** `POST /ingest`, `POST /evaluate/{invoice_id}`, `GET /decision/{invoice_id}`, `GET /audit/{invoice_id}`, human action routes, and `POST /v1/evaluate` (one-shot without prior ingest). |
| `app/__init__.py` | Package marker. |
| `app/core/decisions.py` | Enum `PaymentDecision`: `AUTO_APPROVE`, `REVIEW_REQUIRED`, `DISPUTE`. |
| `app/core/__init__.py` | Package marker. |
| `app/schemas/dux.py` | **Pydantic models** for DUX-shaped JSON: `Invoice`, `Shipment`, `Contract`, `DuxBundle`, line items, accessorials, tolerances. |
| `app/schemas/ai.py` | **Pydantic model** `AiReasoningOutput` — strict JSON shape for the AI layer (decision, severity, confidence, explanation, risk factors, recommended action). |
| `app/schemas/__init__.py` | Re-exports public schema types. |
| `app/services/pipeline.py` | **Thin wrapper** re-exporting `run_evaluation` and `run_evaluation_by_invoice_id` from `services.decision_engine` for older import paths. |
| `app/services/llm.py` | **Shim** re-exporting `build_deterministic_ai` and `run_ai_enrichment` from `services.ai_reasoner`. |
| `app/services/linking.py` | **Entity linking** `EntityLink` (same concept as `services/linking.py`): aligns invoice, shipment, and contract keys. |
| `app/services/rules.py` | **Legacy / older rule set** (many internal rule ids). The **active** engine is `services/rules.py` (five product rules). This file is kept for reference; the running app uses `services/`. |
| `app/services/__init__.py` | Package marker. |
| `app/db/__init__.py` | Re-exports `db.models` (convenient `from app.db import ...` style). |
| `app/db/audit.py` | **Shim** re-exporting the same public functions as `db.models` (legacy path `app.db.audit`). |

### `services/` (canonical)

| File | Purpose |
|------|---------|
| `services/__init__.py` | Package marker. |
| `services/decision_engine.py` | **Orchestration:** `run_evaluation` (optional existing invoice id), `run_evaluation_by_invoice_id` (load from DB), wires rules → optional AI → `db.models.persist_run`, returns result dict including `elapsed_ms`. |
| `services/rules.py` | **Five** deterministic rules with stable ids: `ARITHMETIC_VALIDATION`, `CONTRACT_RATE_VALIDATION`, `SHIPMENT_VALIDATION`, `DUPLICATE_DETECTION`, `ACCESSORIAL_VALIDATION`. Produces a single engine decision. |
| `services/ai_reasoner.py` | Deterministic JSON template + optional **Groq** chat completion (`json_object`); **never** overrides the engine’s decision. |
| `services/linking.py` | `EntityLink` (invoice ↔ shipment ↔ contract) for the canonical engine. |

### `db/models.py`

Central place for:

- `get_connection`, `init_db`, **schema** (`shipments`, `contracts`, `invoices`, `payment_decisions`, `audit_log`), lightweight **migrations** (e.g. new columns on existing DBs).
- **`ingest_bundle`**: store DUX JSON only (no full evaluation).
- **`load_bundle`**: reload `DuxBundle` by `invoice_id`.
- **`persist_run`**: after evaluation, upsert related rows, insert `payment_decisions` and per-rule + AI + system audit rows; supports **re-evaluate** of an already-ingested invoice via `existing_invoice_id`.
- **`duplicate_flags`**: duplicate heuristics (same invoice number + carrier; or same shipment + similar total) with **exclude** id for self-matching on re-run.
- **`list_invoices`**, **`get_decision`**, **`get_audit_trail`**, **`set_lifecycle`** (human actions + audit).
- **`risk_and_confidence`**: maps engine outcome to stored risk and confidence strings.

---

## The five engine rules (deterministic)

Rules are implemented in `services/rules.py` and appear in API/UI as `rule_engine.audit_steps`.

1. **ARITHMETIC_VALIDATION** — Sum of line items and accessorial charges must equal `invoice.total_amount`.
2. **CONTRACT_RATE_VALIDATION** — Base (line-haul) vs `contracted_rate` within `tolerance_thresholds`; optional tension vs `agreed_rate` (may set `rules_conflict` for AI context).
3. **SHIPMENT_VALIDATION** — Shipment object present; IDs consistent; `delivery_status` must indicate **completed** delivery.
4. **DUPLICATE_DETECTION** — Uses `db.models.duplicate_flags` (invoice number + carrier, and/or shipment + similar total for same carrier, excluding the current row on re-evaluation).
5. **ACCESSORIAL_VALIDATION** — Accessorial codes and amounts must match `accessorial_rules` on the contract when accessorials are present.

**Aggregation:** any **block**-severity failure → `DISPUTE`; else any **warn** → `REVIEW_REQUIRED`; else `AUTO_APPROVE`.

The LLM is only invoked in situations like dispute path, missing context, or conflicting signals (see `services/decision_engine._invoke_ai`).

---

## Requirements

- Python **3.10+** (3.11 recommended on Windows as used in development).
- Optional: **Groq API key** for non-template AI phrasing (deterministic path works without it).

---

## Installation

From the repository root (e.g. `d:\Freight-AutoPilot`):

```bash
python -m venv .venv
```

**Windows (PowerShell):**

```powershell
.\.venv\Scripts\pip install -r requirements.txt
```

**macOS / Linux:**

```bash
source .venv/bin/activate
pip install -r requirements.txt
```

All commands below assume the **project root** is the current working directory and that the virtual environment is active (or you use the full path to `python` inside `.venv`).

---

## How to run

### 1) API server (FastAPI + Uvicorn)

```bash
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- Interactive docs: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
- Health: `GET /health`

### 2) Streamlit UI (operator dashboard)

```bash
streamlit run app.py
```

Open the app in the browser. Use the sidebar to switch between **Dashboard**, **Invoice review**, and **Audit explorer**.

> Streamlit **imports the Python services directly** (no requirement to run the API for the default UI flows on one machine). You can still point integrations at the HTTP API for separate processes.

### 3) One-command smoke test (no server)

```bash
python smoke_eval.py
```

Uses a dedicated DB file `data/smoke_eval.db` (set via `FREIGHTPAY_SQLITE_PATH` inside the script) so it does not collide with your main `data/freightpay.db` by default.

---

## Environment variables

Copy `.env.example` to `.env` and set values locally (Uvicorn/Streamlit do not load `.env` automatically unless you use a loader or shell export).

| Variable | Effect |
|----------|--------|
| `FREIGHTPAY_SQLITE_PATH` | Path to the SQLite file. Default: `data/freightpay.db` under the project root (from `db/models.py`). `smoke_eval.py` overrides this to `data/smoke_eval.db`. |
| `GROQ_API_KEY` | If set, `services/ai_reasoner.py` calls Groq’s OpenAI-compatible API for JSON enrichment. If unset, only deterministic `AiReasoningOutput` is used. |
| `GROQ_MODEL` | Groq model id (default in code: `llama-3.3-70b-versatile`). Alternatives: `llama-3.1-8b-instant`, etc. |
| `GROQ_BASE_URL` | Optional; default `https://api.groq.com/openai/v1`. |
| `FREIGHTPAY_LLM_MODEL` | Optional alias: if `GROQ_MODEL` is unset, this can supply the model id. |

---

## Typical workflows

### A) Ingest first, then evaluate (recommended for demos)

1. `POST /ingest` with a `DuxBundle` JSON body → returns `invoice_id`.
2. `POST /evaluate/{invoice_id}` → runs the engine, persists, returns the full `result` object.
3. `GET /decision/{invoice_id}` and `GET /audit/{invoice_id}` for read models and lineage.
4. Optionally `POST /approve/{invoice_id}` (or `dispute` / `review`) to record a human action.

**Duplicate handling:** the engine passes **`exclude_invoice_id`** when evaluating an existing row so the **same** ingested invoice is not treated as a duplicate of itself.

### B) One-shot evaluation (no prior ingest)

`POST /v1/evaluate` with a full `DuxBundle` body. Creates/updates storage as implemented in `db.models.persist_run` (without a prior `INGESTED`-only row).

### C) From Streamlit (Invoice review)

1. Paste DUX JSON (sample is pre-filled in **Invoice review**).
2. **Ingest only** — stores the bundle.
3. **Evaluate ingested** — runs `run_evaluation_by_invoice_id` and shows rules + AI JSON.
4. Use **Approve / Dispute / Request review** to write lifecycle + human audit when an `invoice_id` is in session.
5. Open **Audit explorer** and enter the same `invoice_id` to see ordered steps.

---

## HTTP API summary

| Method & path | Description |
|---------------|-------------|
| `GET /health` | Liveness. |
| `POST /ingest` | Body: `DuxBundle` JSON. Returns `{ "invoice_id": <int> }`. |
| `POST /evaluate/{invoice_id}` | Runs evaluation for stored invoice. |
| `POST /v1/evaluate` | One-shot evaluation (full body). |
| `GET /decision/{invoice_id}` | Latest `payment_decisions` row (+ parsed engine/AI JSON if stored). |
| `GET /audit/{invoice_id}` | All `audit_log` rows for that invoice (chronological). |
| `POST /approve/{invoice_id}` | Sets human lifecycle and appends audit. |
| `POST /dispute/{invoice_id}` | Same, disputed disposition. |
| `POST /review/{invoice_id}` | Same, review requested disposition. |

Request/response models follow **Pydantic** validation from `app/schemas/dux.py` for inputs.

---

## Database

- **Location:** `FREIGHTPAY_SQLITE_PATH` or default `data/freightpay.db`.
- **Tables (logical roles):** `shipments`, `contracts`, `invoices` (with `raw_json` snapshot and `lifecycle_status`), `payment_decisions`, `audit_log`.
- **Audit sources:** `RULE_ENGINE`, `AI`, `SYSTEM`, `HUMAN` (see `db.models` constants).

You can inspect the file with any SQLite client (DBeaver, `sqlite3` CLI, etc.).

---

## Project conventions

- **Imports:** Run the app and tests with the **repository root** on `PYTHONPATH` (default when you `cd` to the repo and run `python` / `uvicorn` / `streamlit`). The root-level packages are `app`, `services`, and `db`.
- **Source of truth for behavior:** `services/*.py` and `db/models.py`. Files under `app/services/rules.py` are **not** the active five-rule set; use `services/rules.py`.

---

## License

See `LICENSE` in the repository (MIT, © 2026 mihikagaonkar as checked in).

---

## Summary

**FreightPay Autopilot** is a **local-first demo** of a **financial control plane** for freight AP: deterministic rules first, optional AI for narrative only, full SQLite audit, FastAPI for automation, and Streamlit for human operators—explicitly **not** competing with DUX, which should remain the **perception** layer for documents.
