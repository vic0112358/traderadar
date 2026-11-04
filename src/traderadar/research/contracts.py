"""Immutable offline research records. No operational scoring contracts are changed."""

import hashlib
import json
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class FrozenRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def fingerprint(value: Any) -> str:
    def encode(item: Any) -> Any:
        if isinstance(item, BaseModel):
            return item.model_dump(mode="json")
        if isinstance(item, (date, datetime)):
            return item.isoformat()
        raise TypeError(type(item).__name__)

    return hashlib.sha256(
        json.dumps(
            value, default=encode, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


class Metric(FrozenRecord):
    value: float | None = None
    status: Literal["READY", "MISSING_INPUT", "INVALID_INPUT", "UNDEFINED"] = "MISSING_INPUT"
    reasons: tuple[str, ...] = ()
    start: date | None = None
    end: date | None = None


def ready(value: float, start: date | None = None, end: date | None = None) -> Metric:
    return Metric(value=value, status="READY", start=start, end=end)


def unknown(
    reason: str,
    status: Literal["READY", "MISSING_INPUT", "INVALID_INPUT", "UNDEFINED"] = "MISSING_INPUT",
) -> Metric:
    return Metric(status=status, reasons=(reason,))


class ShadowConfig(FrozenRecord):
    enabled: bool = False
    mode: Literal["shadow"] = "shadow"
    target_max_known_age_sessions: int = Field(default=252, ge=1)
    round_number_targets: Literal[False] = False
    age_tau: float = Field(default=2, gt=0, allow_inf_nan=False)
    daily_windows: tuple[int, ...] = (5, 20, 60)
    weekly_windows: tuple[int, ...] = (4, 12)
    breadth_min_coverage: float = Field(default=0.90, ge=0, le=1)
    flat_tolerance: Literal[0] = 0
    pivot_left: int = Field(default=5, ge=1)
    pivot_right: int = Field(default=5, ge=1)
    equal_tolerance_atr: float = Field(default=0.1, ge=0, allow_inf_nan=False)
    equal_pair_max_gap_bars: int = Field(default=60, ge=1)
    level_max_origin_age_bars: int = Field(default=120, ge=1)
    level_max_known_age_bars: int = Field(default=60, ge=1)
    level_max_distance_atr: float = Field(default=3, gt=0, allow_inf_nan=False)
    sequence_eql_to_sweep_max_bars: int = Field(default=20, ge=1)
    sequence_sweep_to_break_max_bars: int = Field(default=10, ge=1)
    sequence_break_to_retest_max_bars: int = Field(default=10, ge=1)
    retest_zone_atr: float = Field(default=0.25, ge=0, allow_inf_nan=False)
    invalidation_buffer_atr: float = Field(default=0, ge=0, allow_inf_nan=False)


class Reference(FrozenRecord):
    source_id: str
    source_type: str
    price: float = Field(gt=0, allow_inf_nan=False)
    origin_session: date
    known_at: date
    price_basis: str = "PROVIDER_SPLIT_ONLY_V1"
    active_since: date | None = None
    invalidated_at: date | None = None
    retired_at: date | None = None
    reference_atr: float | None = None
    buffer_atr: float = 0
    provenance: dict[str, Any] = Field(default_factory=dict)


class Snapshot(FrozenRecord):
    version: str
    run_id: str
    observation_id: int | str
    security_id: int
    decision_session: date
    price_basis: str
    input_fingerprint: str
    configuration_fingerprint: str
    availability_cutoff: datetime | None = None
    input_observed_at: datetime | None = None
    reconstructed: bool = True
    reasons: tuple[str, ...] = ()


class TradeGeometrySnapshot(Snapshot):
    version: str = "GEOMETRY_SHADOW_V1"
    setup: str
    touch_session: date | None = None
    confirmation_session: date | None = None
    invalidation: Reference | None = None
    historical_target: Reference | None = None
    historical_target_status: Literal["AHEAD", "TOUCHED", "EXHAUSTED", "UNKNOWN"] = "UNKNOWN"
    first_resistance: Reference | None = None
    target_state: str = "NO_KNOWN_TARGET"
    metrics: dict[str, Metric]
    diagnostics: dict[str, Any] = Field(default_factory=dict)
    cutoff_policy: str = "target_known_before_confirmation;resistance_known_by_decision"


class BenchmarkMapping(FrozenRecord):
    security_id: int
    benchmark_id: int
    role: Literal["market", "sector", "comparable"]
    asset_type: Literal["STOCK", "ETF"]
    version: str
    effective_from: date
    effective_to: date | None = None
    known_at: datetime
    source: str
    evidence_hash: str
    classification_system: str = "explicit"
    classification_version: str = "1"


class RelativeStrengthSnapshot(Snapshot):
    version: str = "RELATIVE_CONTEXT_SHADOW_V1"
    mappings: tuple[BenchmarkMapping, ...] = ()
    metrics: dict[str, Metric]
    regimes: dict[str, str] = Field(default_factory=dict)
    coverage: dict[str, Any] = Field(default_factory=dict)
    week_end: date | None = None


class Pivot(FrozenRecord):
    pivot_id: str
    side: Literal["high", "low"]
    price: float
    origin_session: date
    confirmed_session: date
    known_at: date
    left: int
    right: int
    origin_index: int
    known_index: int
    provisional: Literal[False] = False


class EqualPair(FrozenRecord):
    pair_id: str
    pivot_ids: tuple[str, str]
    origin_sessions: tuple[date, date]
    known_sessions: tuple[date, date]
    formation_session: date
    confirmation_session: date
    reference_atr: float
    atr_session: date
    signed_difference: float
    absolute_difference_atr: float
    tolerance_atr: float
    pair_gap_bars: int


class ActiveLevel(FrozenRecord):
    level_id: str
    source_ids: tuple[str, ...]
    source_type: str
    price: float
    known_at: date
    active_since: date
    origin_session: date
    invalidated_at: date | None = None
    retired_at: date | None = None
    reasons: tuple[str, ...] = ()
    distance_atr: float | None = None
    relevant: bool | None = None
    last_touch: date | None = None
    origin_age_bars: int = 0
    known_age_bars: int = 0


class StructureEvent(FrozenRecord):
    event_id: str
    event_type: str
    direction: str
    event_session: date
    known_at: date
    source_level_ids: tuple[str, ...]
    evidence_ohlc: tuple[float, float, float, float]
    prior_bias: str | None = None
    penetration_atr: float | None = None
    reclaim_atr: float | None = None
    invalidated_at: date | None = None


class Sequence(FrozenRecord):
    sequence_id: str
    eql_id: str
    state: str
    state_known_at: date
    sweep_id: str | None = None
    reclaim_id: str | None = None
    break_id: str | None = None
    retest_id: str | None = None
    break_reference: Pivot | None = None
    zone: tuple[float, float] | None = None
    stage_ages: dict[str, int] = Field(default_factory=dict)
    invalidated_at: date | None = None
    reasons: tuple[str, ...] = ()
    version: str = "SMC_SEQUENCE_SHADOW_V1"


class SequenceSnapshot(Snapshot):
    version: str = "SMC_SEQUENCE_SHADOW_V1"
    timeframe: Literal["1d", "1w"] = "1d"
    pivots: tuple[Pivot, ...] = ()
    pairs: tuple[EqualPair, ...] = ()
    levels: tuple[ActiveLevel, ...] = ()
    events: tuple[StructureEvent, ...] = ()
    sequences: tuple[Sequence, ...] = ()
    selected_sequence_id: str | None = None
    diagnostics: dict[str, Any] = Field(default_factory=dict)
