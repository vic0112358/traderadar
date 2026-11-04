"""Validate independent price and volume streams without guessing adjustments."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from math import isfinite

from traderadar.market.calendar import MarketCalendar, NYSECalendar

from .contracts import FeatureBar, FeatureConfig


@dataclass
class PreparedInput:
    bar: FeatureBar
    price_valid: bool
    volume_valid: bool
    price_count: int
    volume_count: int
    joint_count: int
    segment_start: date | None
    gap: bool
    price_reason: str | None
    volume_reason: str | None


def prepare_inputs(
    bars: Sequence[FeatureBar],
    config: FeatureConfig,
    calendar: MarketCalendar | None = None,
) -> list[PreparedInput]:
    calendar = calendar or NYSECalendar()
    result: list[PreparedInput] = []
    pc = vc = jc = 0
    start = None
    previous = None
    for bar in bars:
        if previous is not None and bar.session_date <= previous:
            raise ValueError("Feature bars must have unique ascending session dates")
        gap = False
        if previous is not None:
            if config.timeframe == "1d":
                gap = len(calendar.sessions(previous, bar.session_date)) != 2
            else:
                prior_week = previous - timedelta(days=previous.weekday())
                this_week = bar.session_date - timedelta(days=bar.session_date.weekday())
                gap = (this_week - prior_week).days != 7
        prices = (bar.open, bar.high, bar.low, bar.close)
        reason = None
        if any(x is None for x in prices):
            reason = "MISSING_PRICE"
        elif any(not isfinite(x) or x <= 0 for x in prices if x is not None):
            reason = "INVALID_PRICE"
        elif bar.price_basis != config.adjustment_version:
            reason = "UNVERIFIED_PRICE_BASIS"
        elif (
            bar.low is not None
            and bar.high is not None
            and bar.open is not None
            and bar.close is not None
            and (bar.low > min(bar.open, bar.close) or bar.high < max(bar.open, bar.close))
        ):
            reason = "INVALID_OHLC"
        vr = (
            "MISSING_VOLUME"
            if bar.volume is None
            else "INVALID_VOLUME"
            if not isfinite(bar.volume) or bar.volume < 0
            else None
        )
        if gap:
            pc = vc = jc = 0
            start = None
        pc = pc + 1 if reason is None else 0
        vc = vc + 1 if vr is None else 0
        jc = jc + 1 if reason is None and vr is None else 0
        if pc == 1:
            start = bar.session_date
        if pc == 0:
            start = None
        result.append(
            PreparedInput(bar, reason is None, vr is None, pc, vc, jc, start, gap, reason, vr)
        )
        previous = bar.session_date
    return result
