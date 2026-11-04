"""Validated policy for observed long-dated call eligibility."""

import hashlib

from pydantic import BaseModel, ConfigDict, Field, model_validator


class LongDatedPolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
    version: str = "long-dated-v1"
    min_days: int = Field(default=365, ge=365)
    min_open_interest: int = Field(default=100, ge=1)
    min_strike_ratio: float = Field(default=0.5, gt=0)
    max_strike_ratio: float = Field(default=1.25, gt=0)
    max_expiries: int = Field(default=4, ge=1, le=100)
    inventory_ttl_seconds: int = Field(default=604800, gt=0)
    chain_ttl_seconds: int = Field(default=86400, gt=0)
    unknown_retry_seconds: int = Field(default=900, gt=0)

    @model_validator(mode="after")
    def ordered_window(self) -> "LongDatedPolicy":
        if self.min_strike_ratio > self.max_strike_ratio:
            raise ValueError("strike ratio bounds must be ordered")
        return self

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()
