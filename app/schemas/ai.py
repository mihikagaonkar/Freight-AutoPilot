"""Strict JSON for the secondary AI reasoning layer."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class AiReasoningOutput(BaseModel):
    decision: Literal["AUTO_APPROVE", "REVIEW_REQUIRED", "DISPUTE"]
    severity: Literal["low", "medium", "high"]
    confidence: float = Field(..., ge=0.0, le=1.0)
    explanation: str
    risk_factors: list[str] = Field(default_factory=list)
    recommended_action: str
