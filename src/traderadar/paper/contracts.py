"""Hypothetical observations do not represent broker executions."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from traderadar.options.contracts import Leg, Record


class PaperRecommendation(Record):
    assessment_id: str
    recommended_at: datetime
    legs: tuple[Leg, ...]
    quantity: int = 1
    entry_policy_version: str = "next-session-side-v1"
    exit_policy_version: str = "trigger-time-expiry-v1"
    status: str = "RECOMMENDED"
    supersedes_id: str | None = None
    entry_window_sessions: int = 3
    target: Decimal | None = None
    invalidation: Decimal | None = None
    time_stop: date | None = None


class PaperFill(Record):
    recommendation_id: str
    contract_id: str
    observation_ids: tuple[str, ...]
    effective_at: datetime
    known_at: datetime
    price: Decimal | None
    fees: Decimal | None
    reason_codes: tuple[str, ...] = ()
    assumed_fill_method: str = "ASK_LONG_BID_SHORT"
    quantity: int


class PaperMark(Record):
    recommendation_id: str
    contract_id: str
    observation_ids: tuple[str, ...]
    effective_at: datetime
    known_at: datetime
    price: Decimal | None
    fees: Decimal | None = None
    reason_codes: tuple[str, ...] = ()
    mark_type: str = "OBSERVED_LIQUIDATION"


class PaperOutcome(Record):
    recommendation_id: str
    observation_ids: tuple[str, ...]
    effective_at: datetime
    known_at: datetime
    track: Literal["RECOMMENDED_EXIT", "HOLD_TO_EXPIRY"]
    exit_reason: str
    gross_pnl: Decimal | None = None
    net_pnl: Decimal | None = None
    max_risk_basis: Decimal | None = None
    completeness: str
    reason_codes: tuple[str, ...] = ()
