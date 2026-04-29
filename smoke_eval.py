"""Run from project root: python smoke_eval.py"""
import os
from pathlib import Path

from app.env_bootstrap import load_dotenv_file

load_dotenv_file()

os.environ["FREIGHTPAY_SQLITE_PATH"] = str(Path(__file__).resolve().parent / "data" / "smoke_eval.db")

from app.schemas.dux import DuxBundle
from services.decision_engine import run_evaluation

b = DuxBundle.model_validate(
    {
        "invoice": {
            "invoice_number": "INV-SMOKE-1",
            "carrier_name": "ACME Carriers",
            "shipment_id": "SHP-1",
            "total_amount": "2500.00",
            "line_items": [{"description": "Linehaul", "amount": "2000.00"}],
            "accessorial_charges": [{"code": "LIFTGATE", "amount": "500.00"}],
        },
        "shipment": {
            "shipment_id": "SHP-1",
            "origin": "A",
            "destination": "B",
            "delivery_status": "DELIVERED",
            "agreed_rate": "2000.00",
        },
        "contract": {
            "carrier_name": "ACME Carriers",
            "lane": "A-B",
            "contracted_rate": "2000.00",
            "tolerance_thresholds": {"rate_abs": "50", "rate_pct": "0"},
            "accessorial_rules": [
                {"code": "LIFTGATE", "max_amount": "500.00", "allowed": True}
            ],
        },
    }
)
print(run_evaluation(b))
