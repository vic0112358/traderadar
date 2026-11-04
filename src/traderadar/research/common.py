"""Shared causal prefix validation."""

from collections.abc import Sequence
from datetime import date, datetime, timedelta
from math import isfinite

from traderadar.features.contracts import FeatureBar
from traderadar.features.smc import atr_series, valid_prices
from traderadar.market.calendar import MarketCalendar, NYSECalendar


def prefix(
    bars: Sequence[FeatureBar],
    decision: date,
    *,
    cutoff: datetime | None = None,
    reconstructed: bool = True,
) -> list[FeatureBar]:
    result = [b for b in bars if b.session_date <= decision]
    if not reconstructed:
        result = [
            b
            for b in result
            if b.fetched_at is not None and cutoff is not None and b.fetched_at <= cutoff
        ]
    return result


def validate(
    bars: Sequence[FeatureBar],
    decision: date,
    *,
    calendar: MarketCalendar | None = None,
    timeframe: str = "1d",
) -> str | None:
    if not bars or bars[-1].session_date != decision:
        return "DECISION_BAR_UNAVAILABLE"
    dates = [b.session_date for b in bars]
    if dates != sorted(set(dates)):
        return "UNORDERED_OR_DUPLICATE_SESSIONS"
    if len({b.price_basis for b in bars}) != 1:
        return "PRICE_BASIS_MISMATCH"
    for b in bars:
        values = (b.open, b.high, b.low, b.close)
        if any(v is None or not isfinite(v) or v <= 0 for v in values):
            return "INVALID_OHLC"
        assert b.low is not None and b.high is not None
        assert b.open is not None and b.close is not None
        if b.low > min(b.open, b.close) or b.high < max(b.open, b.close) or b.low > b.high:
            return "INVALID_OHLC"
    calendar = calendar or NYSECalendar()
    if timeframe == "1d":
        expected = calendar.sessions(dates[0], decision)
    else:
        expected = []
        start = dates[0] - timedelta(days=dates[0].weekday())
        while start <= decision:
            week = calendar.sessions(start, start + timedelta(days=6))
            if week and week[-1] <= decision:
                expected.append(week[-1])
            start += timedelta(days=7)
    return None if dates == expected else "GAPPED_SESSIONS"


def atrs(bars: Sequence[FeatureBar]) -> list[float | None]:
    return atr_series(valid_prices(list(bars)))
