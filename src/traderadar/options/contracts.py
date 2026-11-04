"""Immutable provider-neutral observations, decimal money per share."""

from datetime import date as Date
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

NY = ZoneInfo("America/New_York")


def now() -> datetime:
    return datetime.now(NY)


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
    schema_version: str = "1"
    id: str = Field(default_factory=lambda: str(uuid4()))
    created_at: datetime = Field(default_factory=now)
    source: str = "file"
    source_record_id: str | None = None
    payload_hash: str | None = None
    policy_version: str = "research-v1"

    @field_validator("*", mode="before")
    @classmethod
    def money_boundary(cls, value: Any, info: Any) -> Any:
        if info.field_name in {
            "strike",
            "multiplier",
            "bid",
            "ask",
            "last",
            "underlying_price",
            "spot",
            "gross_pnl",
            "execution_cost",
            "fees",
            "net_pnl",
            "price",
            "target",
            "invalidation",
            "max_risk_basis",
        }:
            if isinstance(value, float):
                raise ValueError("money interchange requires decimal strings, not binary floats")
        return value

    @field_validator("*")
    @classmethod
    def aware(cls, value: Any) -> Any:
        if isinstance(value, datetime):
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("timezone-aware timestamp required")
            return value.astimezone(NY)
        if isinstance(value, Decimal) and not value.is_finite():
            raise ValueError("finite decimal required")
        return value


class OptionContract(Record):
    security_id: int
    provider_contract_id: str
    osi_symbol: str | None = None
    right: Literal["CALL", "PUT"]
    expiration: Date
    strike: Decimal = Field(gt=0)
    multiplier: Decimal = Field(gt=0)
    exercise_style: Literal["AMERICAN", "EUROPEAN", "UNKNOWN"] = "UNKNOWN"
    settlement: Literal["PHYSICAL", "CASH", "UNKNOWN"] = "UNKNOWN"
    currency: str = "USD"
    deliverable_id: str
    adjustment_version: str
    valid_from: datetime
    valid_to: datetime | None = None
    standard_deliverable: bool = False

    @model_validator(mode="after")
    def validity_interval(self) -> "OptionContract":
        if self.valid_to is not None and self.valid_to <= self.valid_from:
            raise ValueError("invalid contract validity interval")
        return self


class OptionQuote(Record):
    contract_id: str
    batch_id: str
    source_as_of: datetime
    fetched_at: datetime
    known_at: datetime
    bid: Decimal | None = Field(default=None, ge=0)
    ask: Decimal | None = Field(default=None, ge=0)
    bid_size: int | None = Field(default=None, ge=0)
    ask_size: int | None = Field(default=None, ge=0)
    last: Decimal | None = Field(default=None, ge=0)
    last_trade_asof: datetime | None = None
    volume: int | None = Field(default=None, ge=0)
    volume_session: Date | None = None
    open_interest: int | None = Field(default=None, ge=0)
    open_interest_asof: Date | None = None
    underlying_price: Decimal | None = Field(default=None, gt=0)
    underlying_asof: datetime | None = None
    market_session: Literal["OPEN", "CLOSED", "HALTED", "UNKNOWN"] = "UNKNOWN"
    feed_delay_seconds: int | None = Field(default=None, ge=0)
    quality_status: str = "IMPORTED"
    reason_codes: tuple[str, ...] = ()

    @model_validator(mode="after")
    def valid_market(self) -> "OptionQuote":
        if self.bid is not None and self.ask is not None and self.bid > self.ask:
            raise ValueError("CROSSED_QUOTE")
        if self.source_as_of > self.fetched_at or self.fetched_at > self.known_at:
            raise ValueError("quote/fetched/known timestamp ordering invalid")
        return self


class OptionAnalytics(Record):
    quote_id: str
    iv: float | None = Field(default=None, gt=0)
    delta: float | None = None
    gamma: float | None = None
    theta: float | None = None
    vega: float | None = None
    greeks_source: Literal["PROVIDER", "MODEL"]
    model_version: str
    input_ids: tuple[str, ...] = ()
    rate_curve_id: str | None = None
    dividend_schedule_id: str | None = None
    day_count: str = "ACT/365"
    theta_unit: str = "currency/share/calendar-day"
    vega_unit: str = "currency/share/volatility-percentage-point"
    iv_solver_status: str = "UNKNOWN"
    surface_id: str | None = None
    coverage: str = "UNKNOWN"
    warnings: tuple[str, ...] = ()


class EventObservation(Record):
    security_id: int
    event_type: str
    scheduled_at: datetime | None = None
    session_timing: Literal["BEFORE_OPEN", "AFTER_CLOSE", "INTRADAY", "UNKNOWN"] = "UNKNOWN"
    date: Date | None = None
    source_url: str | None = None
    published_at: datetime | None = None
    known_at: datetime
    retrieved_at: datetime
    confidence: Literal["CONFIRMED", "ESTIMATED", "CONFLICTING", "UNKNOWN"] = "UNKNOWN"
    supersedes_id: str | None = None


class VolatilityContext(Record):
    security_id: int
    asof: datetime
    known_at: datetime
    tenor_sessions: int
    iv_surface_id: str | None = None
    historical_iv_definition: str | None = None
    history_start: Date | None = None
    history_end: Date | None = None
    history_count: int = 0
    iv_percentile: float | None = None
    realized_forecast: float | None = None
    forecast_model_version: str | None = None
    coverage_status: str = "UNKNOWN"
    input_ids: tuple[str, ...] = ()


class Leg(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    contract_id: str
    signed_quantity: int

    @field_validator("signed_quantity")
    @classmethod
    def nonzero(cls, value: int) -> int:
        if not value:
            raise ValueError("quantity cannot be zero")
        return value


class ContractAssessment(Record):
    candidate_observation_id: str
    thesis_id: str
    leg_ids: tuple[Leg, ...]
    quote_ids: tuple[str, ...]
    assessed_at: datetime
    liquidity_status: str
    economics_status: str
    missing_inputs: tuple[str, ...] = ()
    scenario_ids: tuple[str, ...] = ()
    event_ids: tuple[str, ...] = ()
    policy_versions: dict[str, str] = Field(default_factory=dict)
    entry_assumption_id: str = "next-session-side-v1"
    warnings: tuple[str, ...] = ()


class ScenarioResult(Record):
    assessment_id: str
    horizon: str
    valuation_at: datetime
    spot: Decimal
    iv_assumption: float | None
    pricing_inputs_id: str
    gross_pnl: Decimal | None = None
    execution_cost: Decimal | None = None
    fees: Decimal | None = None
    net_pnl: Decimal | None = None
    return_on_debit_or_max_risk: Decimal | None = None
    probability: float | None = None
    probability_model_id: str | None = None
    valuation_status: str
    accounting_convention: str = "MODEL_MID_MINUS_SPREADS_ONCE"


class PricingInputRecord(Record):
    rate: float | None
    dividend_yield: float | None
    dividend_schedule_known: bool
    discrete_cash_dividends: bool
    steps: int
    model_version: str
    day_count: str = "ACT/365"
    dividend_convention: str = "EXPLICIT_CONTINUOUS_YIELD; DISCRETE_CASH_UNSUPPORTED"
    scenario_spot_convention: str = "EXPLICIT_CALLER_SPOTS_OR_90_100_110_PERCENT_OBSERVED_SPOT"
    spread_convention: str = "FROZEN_OBSERVED_WIDTH_ENTRY_EXIT_HALF_SPREADS_ONCE"
