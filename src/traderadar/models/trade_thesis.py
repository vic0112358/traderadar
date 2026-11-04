"""Underlying scenarios with frozen causal reference provenance."""

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class TargetReference(BaseModel):
    price: float = Field(gt=0, allow_inf_nan=False)
    kind: str
    source_id: str
    known_at: date | datetime
    price_basis: str
    inputs: dict[str, Any] = Field(default_factory=dict)


class ThesisDraft(BaseModel):
    security_id: int
    profile: str
    setup: str
    signal_spot: float | None
    technical_entry_trigger: dict[str, bool | None] = Field(default_factory=dict)
    target_candidates: list[TargetReference] = Field(default_factory=list)
    selected_target: TargetReference | None = None
    invalidation_price: float | None = None
    invalidation_reference: dict[str, Any] = Field(default_factory=dict)
    target_date: date | None = None
    invalidation_horizon_days: int | None = None
    status: Literal["INCOMPLETE", "SCENARIO_READY"] = "INCOMPLETE"
    missing_inputs: list[str] = Field(default_factory=list)
