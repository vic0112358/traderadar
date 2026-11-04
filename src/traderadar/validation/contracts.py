"""Preregistered chronological specifications."""

from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Fold(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    train_start: date
    train_end: date
    test_start: date
    test_end: date

    @model_validator(mode="after")
    def ordered(self) -> "Fold":
        if not self.train_start <= self.train_end < self.test_start <= self.test_end:
            raise ValueError("Folds must be strictly chronological")
        return self


class TrialSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    hypothesis: str
    primary_endpoint: str = "net_benchmark_relative_return"
    dataset_manifest: dict[str, Any]
    policy_hash: str
    strategy_versions: list[str]
    folds: list[Fold] = Field(min_length=1)
    holdout_start: date
    holdout_end: date
    embargo_sessions: int = Field(default=20, ge=20)
    outcome_ids: list[int]
    ablations: list[str] = Field(default_factory=list)
    comparison_groups: dict[str, list[int]] = Field(default_factory=dict)
    bootstrap_seed: int = 0
    bootstrap_replicates: int = Field(default=1000, ge=100)
    block_days: int = Field(default=28, ge=1)
    costs: dict[str, float] = Field(default_factory=dict)
    gates: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def holdout(self) -> "TrialSpec":
        if self.holdout_start > self.holdout_end or any(
            f.test_end >= self.holdout_start for f in self.folds
        ):
            raise ValueError("Holdout must follow every development fold")
        if self.dataset_manifest.get("coverage") not in (
            "reconstructed_current_universe",
            "prospective",
            "strict_point_in_time",
        ):
            raise ValueError("Explicit knowledge coverage required")
        if self.dataset_manifest.get("coverage") == "strict_point_in_time" and not all(
            self.dataset_manifest.get(k)
            for k in ("membership_verified", "identity_verified", "availability_verified")
        ):
            raise ValueError("Strict point-in-time evidence unavailable")
        return self
