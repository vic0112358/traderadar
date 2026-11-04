"""Explicit return conversion; no forward fills or adjustment assumptions."""

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any, NoReturn

from .contracts import ReturnPoint, ReturnSample, identity


def returns_from_prices(
    *,
    security_id: int,
    prices: Sequence[tuple[date, Decimal | float]],
    known_at: datetime,
    adjustment_basis: str,
    currency: str = "USD",
    calendar_id: str = "XNYS",
    bar_revision_ids: Sequence[str] = (),
) -> NoReturn:
    """prices is an ordered sequence of (session, adjusted close); gaps stay absent.

    Callers must provide consecutive-session evidence: multi-session changes cannot
    be relabeled daily returns. Use explicit ReturnSample for calendar-aware inputs.
    """
    raise ValueError(
        "Use returns_from_bars with expected_sessions; gaps cannot imply daily returns"
    )


def returns_from_bars(
    *,
    security_id: int,
    prices: Sequence[tuple[date, Decimal | float]],
    expected_sessions: Sequence[date],
    known_at: datetime,
    adjustment_basis: str,
    currency: str = "USD",
    calendar_id: str = "XNYS",
    bar_revision_ids: Sequence[str] = (),
    return_definition: str = "SPLIT_ADJUSTED_PRICE_RETURN",
) -> ReturnSample:
    from math import isfinite

    rows = list(prices)
    if [d for d, _ in rows] != sorted({d for d, _ in rows}):
        raise ValueError("prices must have unique ordered sessions")
    if any(not isfinite(float(p)) or p <= 0 for _, p in rows):
        raise ValueError("prices must be positive finite")
    lookup = dict(rows)
    sessions = list(expected_sessions)
    if sessions != sorted(set(sessions)):
        raise ValueError("expected sessions must be ordered unique")
    points = tuple(
        ReturnPoint(session=b, value=float(lookup[b]) / float(lookup[a]) - 1)
        for a, b in zip(sessions, sessions[1:])
        if a in lookup and b in lookup
    )
    payload: dict[str, Any] = dict(
        security_id=security_id,
        points=points,
        known_at=known_at,
        adjustment_basis=adjustment_basis,
        currency=currency,
        calendar_id=calendar_id,
        bar_revision_ids=tuple(bar_revision_ids),
        return_definition=return_definition,
        missing_sessions=tuple(d for d in sessions if d not in lookup),
    )
    return ReturnSample(id=identity(payload), **payload)
