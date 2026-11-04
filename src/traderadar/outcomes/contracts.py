"""Frozen underlying-share label contracts; price returns exclude dividends."""

from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any

from traderadar.strategies.repository import fingerprint


@dataclass(frozen=True)
class OutcomePolicy:
    version: str = "equity_outcomes_v1"
    slippage_bps: float = 5.0
    fee_bps: float = 0.0
    calendar: str = "XNYS"
    price_basis: str = "split_adjusted_ex_dividends"
    max_sessions: int = 20

    def __post_init__(self) -> None:
        if self.slippage_bps < 0 or self.fee_bps < 0 or self.max_sessions != 20:
            raise ValueError("Invalid costs or v1 horizon")

    @property
    def fingerprint(self) -> str:
        return fingerprint(asdict(self))


@dataclass(frozen=True)
class Bar:
    session: date
    open: float
    high: float
    low: float
    close: float
    source: dict[str, Any] = field(default_factory=dict)
    valid: bool = True


@dataclass(frozen=True)
class EntryPlan:
    session: date
    sessions: tuple[date, ...]
    price: float | None
    stop: float | None = None
    target: float | None = None
    missing_resolved: bool = False
    censored: bool = False
    unavailable_reason: str | None = None


@dataclass(frozen=True)
class Label:
    horizon: str
    state: str
    entry_session: date
    end_session: date | None = None
    metrics: dict[str, Any] = field(default_factory=dict)
