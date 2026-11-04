"""Recommendation-only eligibility using complete split-only daily history."""

import math
from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any, TypeGuard

from traderadar.features.contracts import FeatureBar


def drawdown_eligibility(
    bars: Sequence[FeatureBar], calendar: Any, expected: date, threshold_pct: float = 40.0
) -> dict[str, Any]:
    """Fail closed when the full trailing calendar window cannot be verified."""
    start = expected - timedelta(weeks=52)
    sessions = calendar.sessions(start, expected)
    evidence: dict[str, Any] = {
        "status": "UNKNOWN",
        "threshold_pct": threshold_pct,
        "high": None,
        "high_date": None,
        "current_close": None,
        "drawdown_pct": None,
        "window_start": start.isoformat(),
        "window_end": expected.isoformat(),
        "price_basis": "PROVIDER_SPLIT_ONLY_V1",
        "expected_sessions": len(sessions),
        "reasons": [],
    }
    reasons = evidence["reasons"]
    window = [b for b in bars if start <= b.session_date <= expected]
    by_date = {b.session_date: b for b in window}
    if not sessions or sessions[-1] != expected:
        reasons.append("DRAWDOWN_52W_CALENDAR_UNAVAILABLE")
    if len(by_date) != len(window):
        reasons.append("DRAWDOWN_52W_DUPLICATE_SESSION")
    missing = [d.isoformat() for d in sessions if d not in by_date]
    if missing:
        reasons.append("DRAWDOWN_52W_INCOMPLETE_HISTORY")
        evidence["missing_sessions"] = missing
    if any(d not in sessions for d in by_date):
        reasons.append("DRAWDOWN_52W_UNSCHEDULED_SESSION")

    def valid(v: Any) -> TypeGuard[float]:
        return isinstance(v, (float, int)) and math.isfinite(v) and v > 0

    for bar in window:
        if bar.timeframe != "1d" or bar.price_basis != evidence["price_basis"]:
            reasons.append("DRAWDOWN_52W_PRICE_BASIS_MISMATCH")
        if not valid(bar.high) or not valid(bar.close) or bar.close > bar.high:
            reasons.append("DRAWDOWN_52W_INVALID_PRICE")
    latest = by_date.get(expected)
    if latest is not None:
        if (
            not valid(latest.open)
            or not valid(latest.high)
            or not valid(latest.low)
            or not valid(latest.close)
        ) or not (
            latest.low
            <= min(latest.open, latest.close)
            <= max(latest.open, latest.close)
            <= latest.high
        ):
            reasons.append("DRAWDOWN_52W_INVALID_CURRENT_OHLC")
    if reasons:
        evidence["reasons"] = list(dict.fromkeys(reasons))
        return evidence
    assert latest is not None and latest.close is not None
    highest = max(window, key=lambda b: b.high if b.high is not None else 0.0)
    assert highest.high is not None
    drawdown = (highest.high - latest.close) / highest.high * 100.0
    evidence.update(
        high=highest.high,
        high_date=highest.session_date.isoformat(),
        current_close=latest.close,
        drawdown_pct=drawdown,
        status="FAIL" if drawdown >= threshold_pct else "PASS",
        reasons=["DRAWDOWN_52W_LIMIT_REACHED"] if drawdown >= threshold_pct else [],
    )
    return evidence
