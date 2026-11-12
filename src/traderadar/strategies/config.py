"""Versioned uncalibrated engineering defaults, never profitability claims."""

import hashlib
import json
import math
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from traderadar.strategies.contracts import SetupType


class ScoreWeights(BaseModel):
    model_config = ConfigDict(extra="forbid")
    location: float = Field(default=15, ge=0, allow_inf_nan=False)
    trend: float = Field(default=10, ge=0, allow_inf_nan=False)
    momentum: float = Field(default=10, ge=0, allow_inf_nan=False)
    participation: float = Field(default=5, ge=0, allow_inf_nan=False)
    smc: float = Field(default=20, ge=0, allow_inf_nan=False)
    freshness: float = Field(default=20, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def total(self) -> "ScoreWeights":
        if not math.isclose(
            self.location
            + self.trend
            + self.momentum
            + self.participation
            + self.smc
            + self.freshness,
            80,
        ):
            raise ValueError("technical weights must total 80; deferred 20 cannot be allocated")
        return self


class LongCallConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    strategy_version: str = "LONG_CALL_TIMING_V3"
    reversal_adopted: bool = False
    enabled_setups: list[SetupType] = Field(default_factory=lambda: list(SetupType))
    ema20_preferred_distance: float = Field(default=3, gt=0, allow_inf_nan=False)
    ema20_outer_distance: float = Field(default=6, gt=0, allow_inf_nan=False)
    ema50_preferred_distance: float = Field(default=5, gt=0, allow_inf_nan=False)
    ema50_outer_distance: float = Field(default=10, gt=0, allow_inf_nan=False)
    long_ema_preferred_distance: float = Field(default=5, gt=0, allow_inf_nan=False)
    long_ema_outer_distance: float = Field(default=10, gt=0, allow_inf_nan=False)
    pullback_lookback: int = Field(default=10, ge=1)
    pullback_atr_fraction: float = Field(default=0.5, ge=0, allow_inf_nan=False)
    max_52week_drawdown_pct: float = Field(
        default=40, gt=0, le=100, allow_inf_nan=False
    )
    cross_max_age: int = Field(default=5, ge=0)
    freshness_max_age: int = Field(default=2, ge=0)
    freshness_max_extension_atr: float = Field(default=1, ge=0, allow_inf_nan=False)
    resistance_lookback: int = Field(default=10, ge=1)
    min_relative_volume: float = Field(default=1.5, gt=0, allow_inf_nan=False)
    breakout_buffer_pct: float = Field(default=0.5, ge=0, allow_inf_nan=False)
    require_stochrsi_rising: bool = True
    require_close_above_resistance: bool = True
    invalidation_atr_buffer: float = Field(default=0.5, ge=0, allow_inf_nan=False)
    seed_policy: Literal["allow-with-warning"] = "allow-with-warning"
    supported_price_basis: Literal["PROVIDER_SPLIT_ONLY_V1"] = "PROVIDER_SPLIT_ONLY_V1"
    target_date: date | None = None
    invalidation_horizon_days: int | None = Field(default=None, gt=0)
    round_number_step: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    core_weights: ScoreWeights = Field(default_factory=ScoreWeights)
    breakout_weights: ScoreWeights = Field(default_factory=ScoreWeights)
    configured_max: Literal[80] = 80
    deferred_max: Literal[20] = 20

    @model_validator(mode="after")
    def bands(self) -> "LongCallConfig":
        for prefix in ("ema20", "ema50", "long_ema"):
            if getattr(self, prefix + "_outer_distance") < getattr(
                self, prefix + "_preferred_distance"
            ):
                raise ValueError("outer distance must be >= preferred distance")
        if len(set(self.enabled_setups)) != len(self.enabled_setups):
            raise ValueError("duplicate enabled setups")
        return self

    @property
    def fingerprint(self) -> str:
        return configuration_fingerprint(self)


def configuration_fingerprint(config: LongCallConfig) -> str:
    return hashlib.sha256(
        json.dumps(
            config.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()
