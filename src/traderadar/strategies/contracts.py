"""Pure, serializable technical screening contracts."""

from datetime import date, datetime
from enum import StrEnum
from typing import Any, Protocol

from pydantic import BaseModel, Field

from traderadar.features.contracts import FeatureBar, FeatureSnapshot
from traderadar.models.trade_thesis import ThesisDraft


class Profile(StrEnum):
    CORE = "CORE"
    TACTICAL = "TACTICAL"


class SetupType(StrEnum):
    CORE_EMA20_PULLBACK = "CORE_EMA20_PULLBACK"
    CORE_EMA50_PULLBACK = "CORE_EMA50_PULLBACK"
    TACTICAL_VOLUME_BREAKOUT = "TACTICAL_VOLUME_BREAKOUT"
    TACTICAL_EMA50_FIRST_BOUNCE = "TACTICAL_EMA50_FIRST_BOUNCE"
    TACTICAL_EMA100_BOUNCE = "TACTICAL_EMA100_BOUNCE"
    TACTICAL_EMA200_BOUNCE = "TACTICAL_EMA200_BOUNCE"


class ScanState(StrEnum):
    NOT_EVALUABLE = "NOT_EVALUABLE"
    NO_SETUP = "NO_SETUP"
    DEVELOPING = "DEVELOPING"
    TECHNICAL_CONFIRMATION = "TECHNICAL_CONFIRMATION"


class StrategyInput(BaseModel):
    security_id: int
    symbol: str
    signal_session: date
    daily: FeatureSnapshot | None = None
    weekly: FeatureSnapshot | None = None
    daily_feature_id: int | None = None
    weekly_feature_id: int | None = None
    bars: list[FeatureBar] = Field(default_factory=list)
    eligibility_pass: bool = True
    eligibility_evidence: dict[str, Any] = Field(default_factory=dict)
    reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    observed_at: datetime | None = None


class ScoreComponent(BaseModel):
    name: str
    value: Any = None
    observations: dict[str, Any] = Field(default_factory=dict)
    earned_points: float | None = None
    maximum: float
    available: bool = False
    reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class TechnicalScore(BaseModel):
    components: list[ScoreComponent]
    earned_points: float
    configured_max: float = 80
    available_max: float
    coverage: float
    technical_normalized: float | None
    full_strategy_max: float = 100
    deferred_max: float = 20


class CandidateAssessment(BaseModel):
    security_id: int
    symbol: str
    profile: Profile
    setup: SetupType
    state: ScanState
    score_contract: str
    signal_session: date
    phase: str | None = None
    score: TechnicalScore | None = None
    target_period: int | None = None
    target_ema: float | None = None
    distance_pct: float | None = None
    reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    confirmation: dict[str, bool | None] = Field(default_factory=dict)
    evidence: dict[str, Any] = Field(default_factory=dict)
    thesis: ThesisDraft | None = None
    candidate_id: str | None = None
    observation_id: int | None = None
    reconstructed: bool = False


class ScanReport(BaseModel):
    expected_session: date
    strategy_version: str
    assessments: list[CandidateAssessment] = Field(default_factory=list)
    ranked_candidates: dict[str, list[CandidateAssessment]] = Field(default_factory=dict)
    errors: list[dict[str, Any]] = Field(default_factory=list)
    evaluated: int = 0
    persisted: int = 0
    reused: int = 0
    counts: dict[str, Any] = Field(default_factory=dict)


class Strategy(Protocol):
    def __call__(self, inputs: StrategyInput, config: Any) -> list[CandidateAssessment]: ...
