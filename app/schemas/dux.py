"""DUX-structured JSON inputs (no OCR in this system)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field


class LineItem(BaseModel):
    description: str | None = None
    amount: Decimal
    line_type: str | None = Field(
        None, description="e.g. linehaul, fuel — optional categorization from DUX"
    )


class AccessorialCharge(BaseModel):
    code: str
    amount: Decimal
    description: str | None = None


class Invoice(BaseModel):
    """Invoice: primary input from DUX."""

    invoice_number: str
    carrier_name: str
    shipment_id: str | None = None
    total_amount: Decimal
    line_items: list[LineItem] = Field(default_factory=list)
    accessorial_charges: list[AccessorialCharge] = Field(default_factory=list)
    # Extension bucket for DUX without schema churn
    metadata: dict[str, Any] = Field(default_factory=dict)


class Shipment(BaseModel):
    shipment_id: str
    origin: str | None = None
    destination: str | None = None
    delivery_status: str = ""
    agreed_rate: Decimal | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class AccessorialRule(BaseModel):
    code: str
    max_amount: Decimal | None = None
    allowed: bool = True
    description: str | None = None


class Contract(BaseModel):
    carrier_name: str
    lane: str | None = None
    contracted_rate: Decimal
    accessorial_rules: list[AccessorialRule] = Field(default_factory=list)
    # e.g. {"rate_abs": "25.00", "rate_pct": "2.5"} for linehaul comparison
    tolerance_thresholds: dict[str, str] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class DuxBundle(BaseModel):
    """Single evaluation: invoice with optional matching shipment/contract from DUX."""

    invoice: Invoice
    shipment: Shipment | None = None
    contract: Contract | None = None
