"""Versioned paper-only portfolio inputs; amounts are currency units, never cents."""

import hashlib
import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal, Self
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

NY = ZoneInfo("America/New_York")


def digest(value: Any) -> str:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), default=str, allow_nan=False
        ).encode()
    ).hexdigest()


def identity(value: Any) -> str:
    return str(uuid5(NAMESPACE_URL, digest(value)))


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
    schema_version: str = "1"

    @field_validator("*", check_fields=False)
    @classmethod
    def aware(cls, value: Any) -> Any:
        if isinstance(value, datetime):
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("timezone-aware timestamp required")
            return value.astimezone(NY)
        return value


class SelectionPolicy(Record):
    version: str = "GREEDY_RESEARCH_V1"
    strategy_profile: str
    score_contract: str
    raw_limit: int = Field(20, ge=1, le=20)
    shortlist_limit: int = Field(5, ge=1)
    budget: Decimal | None = Field(None, gt=0)
    currency: str = "USD"
    max_contracts_per_underlying: int = Field(1, ge=1)
    max_premium_per_name: Decimal | None = Field(None, gt=0)
    max_total_premium: Decimal | None = Field(None, gt=0)
    max_defined_risk: Decimal | None = Field(None, gt=0)
    max_sector_fraction: Decimal = Field(Decimal("0.40"), gt=0, le=1)
    max_cluster_names: int = Field(1, ge=1)
    correlation_threshold: float = Field(0.80, gt=0, le=1)
    correlation_window_sessions: int = Field(126, ge=2)
    min_pair_observations: int = Field(90, ge=2)
    holdings_max_age_days: int = Field(90, ge=0)
    holdings_overlap_threshold: float = Field(0.20, gt=0, le=1)
    unknown_exposure_policy: Literal["REVIEW_REQUIRED", "PARTIAL_COVERAGE_SIMULATION"] = (
        "REVIEW_REQUIRED"
    )
    tie_break_version: str = "EXISTING_PHASE_FRESHNESS_MULTIPLIER_V1"
    budget_basis: Literal["INCREMENTAL_PAPER", "TOTAL_PAPER"] = "INCREMENTAL_PAPER"
    provisional: bool = True


class ReturnPoint(Record):
    session: date
    value: float


class ReturnSample(Record):
    id: str
    security_id: int
    known_at: datetime
    adjustment_basis: str
    calendar_id: str = "XNYS"
    currency: str = "USD"
    return_definition: str = "SPLIT_ADJUSTED_PRICE_RETURN"
    bar_revision_ids: tuple[str, ...] = ()
    points: tuple[ReturnPoint, ...]
    missing_sessions: tuple[date, ...] = ()
    warnings: tuple[str, ...] = ()

    @model_validator(mode="after")
    def ordered(self) -> Self:
        dates = [p.session for p in self.points]
        if dates != sorted(set(dates)):
            raise ValueError("return sessions must be ordered and unique")
        return self


class Constituent(Record):
    security_id: int
    weight: Decimal = Field(ge=0, le=1)


class HoldingsSnapshot(Record):
    id: str
    fund_security_id: int
    effective_date: date
    published_at: datetime | None = None
    known_at: datetime
    source: str
    constituents: tuple[Constituent, ...]
    unmapped_weight: Decimal = Field(Decimal(0), ge=0, le=1)
    stale_after: datetime

    @model_validator(mode="after")
    def weights(self) -> Self:
        if len({c.security_id for c in self.constituents}) != len(self.constituents):
            raise ValueError("duplicate constituent")
        if sum((c.weight for c in self.constituents), self.unmapped_weight) > 1:
            raise ValueError("holdings weights exceed one")
        return self


class SectorSnapshot(Record):
    id: str
    security_id: int
    sector: str | None
    is_fund: bool = False
    known_at: datetime
    asof: datetime
    stale_after: datetime
    source: str


class PairExposure(Record):
    id: str
    left_security_id: int
    right_security_id: int
    asof: datetime
    return_sample_ids: tuple[str, ...] = ()
    correlation: float | None = None
    pair_count: int = 0
    method: str = "PAIRWISE_PEARSON_NO_FILL"
    window: int
    status: Literal["READY", "INSUFFICIENT", "STALE", "INCOMPATIBLE"]
    sector_match: bool | None = None
    holdings_overlap: float | None = None
    holdings_snapshot_ids: tuple[str, ...] = ()
    overlap_status: str = "OVERLAP_UNKNOWN"
    coverage: dict[str, Any] = Field(default_factory=dict)


class Position(Record):
    security_id: int
    contract_id: str | None = None
    signed_quantity: int
    cost_basis: Decimal | None = None
    currency: str
    defined_risk: Decimal | None = Field(None, ge=0)
    sector: str | None = None


class PositionInputSnapshot(Record):
    id: str
    authorized_source: Literal["USER_FILE", "USER_ENTRY"]
    asof: datetime
    known_at: datetime
    positions: tuple[Position, ...]
    valuation_ids: tuple[str, ...] = ()
    coverage: str = "USER_PROVIDED_UNVERIFIED"
    consent_scope: str


class ExactContract(Record):
    recommendation_id: str
    candidate_id: str
    assessment_id: str
    security_id: int
    contract_id: str
    legs: tuple[dict[str, Any], ...]
    currency: str
    known_at: datetime
    eligible: bool
    entry_policy_version: str
    premium_per_unit: Decimal = Field(ge=0)
    risk_per_unit: Decimal = Field(gt=0)
    fees_per_unit: Decimal = Field(Decimal(0), ge=0)
    contingency_per_unit: Decimal = Field(Decimal(0), ge=0)
    quoted_size: int = Field(ge=0)
    debit_or_credit: Literal["DEBIT", "CREDIT"]

    @model_validator(mode="after")
    def conservative_economics(self) -> Self:
        if self.debit_or_credit == "DEBIT" and self.risk_per_unit < self.premium_per_unit:
            raise ValueError("debit option risk cannot be below full premium")
        if not self.legs or not self.contract_id or not self.entry_policy_version:
            raise ValueError("exact legs, contract identity and entry policy required")
        return self


class SelectionDecision(Record):
    candidate_id: str
    security_id: int
    raw_rank: int | None
    selected_rank: int | None = None
    status: Literal["SELECTED", "EXCLUDED", "UNKNOWN"]
    reason_codes: tuple[str, ...]
    constraint_values: dict[str, Any] = Field(default_factory=dict)
    conflicts_with_ids: tuple[str, ...] = ()
    assessment_id: str | None = None


class SelectionRun(Record):
    id: str
    shared_report_id: str | None
    asof: datetime
    policy: SelectionPolicy
    raw_rank_ids: tuple[str, ...]
    ordered_shortlist_ids: tuple[str, ...]
    decisions: tuple[SelectionDecision, ...]
    pair_exposures: tuple[PairExposure, ...]
    clusters: dict[int, int]
    status: Literal["COMPLETE", "PARTIAL", "INFEASIBLE"]
    input_manifest_hash: str
    limitations: tuple[str, ...] = (
        "Greedy heuristic; not a global optimum.",
        "Provisional research thresholds; no option-tail diversification claim.",
    )


class PaperAllocation(Record):
    id: str
    run_id: str
    recommendation_id: str
    candidate_id: str
    legs: tuple[dict[str, Any], ...]
    integer_quantity: int
    assumed_entry_debit_or_credit: Decimal
    fees: Decimal
    premium_at_risk: Decimal
    defined_max_risk: Decimal
    budget_reserved: Decimal
    allocation_status: Literal["PROPOSED", "UNFILLED"]
    entry_policy_version: str
    constraint_manifest: dict[str, Any]


class AllocationResult(Record):
    id: str
    run_id: str
    asof: datetime
    budget: Decimal
    currency: str
    allocations: tuple[PaperAllocation, ...]
    omissions: dict[str, str]
    reserved: Decimal
    residual_cash: Decimal
    status: str
