"""Versioned, serializable contracts for the offline feature engine."""

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

Timeframe = Literal["1d", "1w"]


class FeatureConfig(BaseModel):
    timeframe: Timeframe = "1d"
    cmf_period: int = Field(default=20, ge=1)
    pivot_left: int = Field(default=5, ge=1)
    pivot_right: int = Field(default=5, ge=1)
    range_swing_length: int = Field(default=50, ge=10, le=250)
    candidate_age: int = Field(default=252, ge=1)
    seed_tolerance: float = Field(default=0.05, ge=0.05, le=0.05)
    advance_close_count: int = Field(default=3, ge=1)
    advance_distance_pct: float = Field(default=5.0, gt=0, allow_inf_nan=False)
    touch_band_pct: float = Field(default=0.5, ge=0, lt=100, allow_inf_nan=False)
    episode_timeout_sessions: int = Field(default=60, ge=1)
    episode_retire_distance_pct: float = Field(default=2.0, gt=0, lt=100, allow_inf_nan=False)
    reaction_sessions: int = Field(default=3, ge=0)
    smc_equal_tolerance_atr: float = Field(default=0.1, ge=0, allow_inf_nan=False)
    timing_fresh_sessions: int = Field(default=2, ge=0)
    timing_max_extension_atr: float = Field(default=1.0, gt=0, allow_inf_nan=False)
    breakout_buffer_pct: float = Field(default=0.5, ge=0, lt=100, allow_inf_nan=False)
    calculation_version: str = "TECHNICAL_V1.4.1"
    adjustment_version: str = "PROVIDER_SPLIT_ONLY_V1"
    discount_band: tuple[float, float] = (0, 5)
    equilibrium_band: tuple[float, float] = (47.5, 52.5)
    premium_band: tuple[float, float] = (95, 100)


class FeatureBar(BaseModel):
    session_date: date
    open: float | None
    high: float | None
    low: float | None
    close: float | None
    volume: float | None
    adjusted_close: float | None = None
    dividends: float = 0
    splits: float = 0
    provider: str = "yahoo"
    fetched_at: datetime | None = None
    receipt_id: int | None = None
    price_basis: str = "PROVIDER_SPLIT_ONLY_V1"
    timeframe: Timeframe = "1d"
    week_start: date | None = None
    week_end: date | None = None
    source_days: list["FeatureBar"] = Field(default_factory=list)


class FeatureValue(BaseModel):
    value: Any = None
    status: Literal["READY", "WARMUP", "MISSING_INPUT", "INVALID_INPUT", "UNDEFINED"] = "WARMUP"
    reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    required_bars: int = 1
    available_bars: int = 0
    seed_updates: int | None = None
    seed_weight: float | None = None
    mature: bool | None = None


class FeatureSnapshot(BaseModel):
    security_id: int | None = None
    provider: str
    timeframe: Timeframe
    session_date: date
    calculation_version: str
    adjustment_version: str
    configuration_fingerprint: str
    input_fingerprint: str
    source_segment_start: date | None
    source_observed_at: datetime | None = None
    source_receipt_ids: list[int] = Field(default_factory=list)
    computed_at: datetime | None = None
    reconstructed: bool = True
    values: dict[str, FeatureValue]
    provenance: dict[str, Any] = Field(default_factory=dict)

    @property
    def readiness(self) -> dict[str, Any]:
        return {k: v.model_dump(exclude={"value"}) for k, v in self.values.items()}
