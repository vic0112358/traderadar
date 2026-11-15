"""Signal dataset: graded signals plus forward excess returns.

Reads stored ``feature_snapshots`` (``FeatureObservation``) and ``daily_prices``;
nothing is recomputed and nothing is forward-filled. A forward return is
``None`` where the price history ends.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from traderadar.db.models import DailyPrice, FeatureObservation, ReversalSignalRow, Security
from traderadar.features.repository import payload_of
from traderadar.reversal.signals import SIGNAL_NAMES, SignalSeries, compute_signals

HORIZONS = (10, 20)
RS_SESSIONS = 20
HISTORY_SESSIONS = 260  # volatility_contraction needs 252 sessions
LOOKBACK_DAYS = 420  # calendar days of history loaded before ``start``
FORWARD_DAYS = 45  # calendar days of prices loaded after ``end`` (20 sessions)

# SignalSeries field -> stored feature key
FEATURE_FIELDS = {
    "atr14": "atr14",
    "atr_pct": "atr_pct",
    "rsi14": "rsi14",
    "stochrsi_k": "stochrsi_k",
    "stochrsi_d": "stochrsi_d",
    "rvol20": "rvol20",
    "ema50": "ema50",
    "pml": "pml",
    "macd_histogram": "macd_histogram",
    "nearest_resistance": "nearest_resistance",
    "bb_lower": "bb_lower20",
    "bb_pct_b": "bb_percent_b",
}
LEVEL_FEATURES = frozenset({"pml", "nearest_resistance"})


@dataclass(frozen=True)
class SignalRow:
    security_id: int
    symbol: str
    session: date
    signals: dict[str, float | None]
    fwd_excess_10: float | None
    fwd_excess_20: float | None


def _number(entry: Any, *, level: bool = False) -> float | None:
    if not isinstance(entry, dict) or entry.get("status") != "READY":
        return None
    value = entry.get("value")
    if isinstance(value, dict) and (level or "price" in value):
        value = value.get("price")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _swing_low_series(
    payloads: list[dict[str, Any]],
) -> tuple[list[float | None], list[float | None]]:
    """Latest confirmed swing low and the distinct one before it, per session."""
    latest: list[float | None] = []
    prior: list[float | None] = []
    current: float | None = None
    previous: float | None = None
    for values in payloads:
        price = _number(values.get("confirmed_low"), level=True)
        if price is not None and price != current:
            previous, current = current, price
        latest.append(current)
        prior.append(previous)
    return latest, prior


def _percentile_ranks(values: dict[int, float]) -> dict[int, float]:
    """Rank percentile in [0, 1]; ties share the average rank."""
    if len(values) < 2:
        return {}
    ordered = sorted(values.items(), key=lambda kv: kv[1])
    ranks: dict[int, float] = {}
    i = 0
    while i < len(ordered):
        j = i
        while j + 1 < len(ordered) and ordered[j + 1][1] == ordered[i][1]:
            j += 1
        for k in range(i, j + 1):
            ranks[ordered[k][0]] = (i + j) / 2 / (len(ordered) - 1)
        i = j + 1
    return ranks


def _table_dataset(session: Session, *, start: date, end: date, provider: str) -> list[SignalRow]:
    stmt = (
        select(ReversalSignalRow, Security.symbol)
        .join(Security, Security.id == ReversalSignalRow.security_id)
        .where(
            ReversalSignalRow.provider == provider,
            ReversalSignalRow.session_date >= start,
            ReversalSignalRow.session_date <= end,
        )
        .order_by(ReversalSignalRow.session_date, Security.symbol, ReversalSignalRow.security_id)
    )
    return [
        SignalRow(
            security_id=row.security_id,
            symbol=symbol,
            session=row.session_date,
            signals={name: getattr(row, name) for name in SIGNAL_NAMES},
            fwd_excess_10=row.fwd_excess_10,
            fwd_excess_20=row.fwd_excess_20,
        )
        for row, symbol in session.execute(stmt)
    ]


def build_dataset(
    session: Session,
    *,
    start: date,
    end: date,
    provider: str = "yfinance",
    source: str = "snapshots",
) -> list[SignalRow]:
    if source == "table":
        return _table_dataset(session, start=start, end=end, provider=provider)
    if source != "snapshots":
        raise ValueError(f"unknown dataset source: {source!r}")
    snapshots: dict[int, dict[date, dict[str, Any]]] = defaultdict(dict)
    rows = session.scalars(
        select(FeatureObservation)
        .where(
            FeatureObservation.provider == provider,
            FeatureObservation.timeframe == "1d",
            FeatureObservation.session_date >= start - timedelta(days=LOOKBACK_DAYS),
            FeatureObservation.session_date <= end,
        )
        .order_by(
            FeatureObservation.session_date, FeatureObservation.computed_at, FeatureObservation.id
        )
    )
    for row in rows:  # later computations of the same day replace earlier ones
        snapshots[row.security_id][row.session_date] = (payload_of(row) or {}).get("values") or {}
    if not snapshots:
        return []

    symbols = dict(
        session.execute(
            select(Security.id, Security.symbol).where(Security.id.in_(snapshots))
        ).all()
    )
    bars: dict[int, dict[date, DailyPrice]] = defaultdict(dict)
    for bar in session.scalars(
        select(DailyPrice)
        .where(
            DailyPrice.provider == provider,
            DailyPrice.security_id.in_(snapshots),
            DailyPrice.date >= start - timedelta(days=LOOKBACK_DAYS),
            DailyPrice.date <= end + timedelta(days=FORWARD_DAYS),
        )
        .order_by(DailyPrice.date)
    ):
        bars[bar.security_id][bar.date] = bar

    series: dict[int, dict[date, SignalSeries]] = {}
    price_ret: dict[int, dict[date, dict[str, float]]] = {}  # per date: rs and forward returns
    for sid, by_day in snapshots.items():
        days = sorted(by_day)
        payloads = [by_day[d] for d in days]
        swing, prior_swing = _swing_low_series(payloads)
        fields: dict[str, list[float | None]] = {
            name: [_number(p.get(key), level=name in LEVEL_FEATURES) for p in payloads]
            for name, key in FEATURE_FIELDS.items()
        }
        sbars = bars.get(sid, {})
        for name in ("open", "high", "low", "close"):
            fields[name] = [getattr(sbars[d], name) if d in sbars else None for d in days]
        fields["swing_low"], fields["prior_swing_low"] = swing, prior_swing
        series[sid] = {}
        for i, day in enumerate(days):
            if day < start or day > end:
                continue
            lo = max(0, i + 1 - HISTORY_SESSIONS)
            series[sid][day] = SignalSeries(**{k: v[lo : i + 1] for k, v in fields.items()})

        ordered = sorted(sbars)
        pos = {d: n for n, d in enumerate(ordered)}
        returns: dict[date, dict[str, float]] = {}
        for day in series[sid]:
            n = pos.get(day)
            if n is None:
                continue
            entry: dict[str, float] = {}
            base = sbars[ordered[n]].close
            if n >= RS_SESSIONS and sbars[ordered[n - RS_SESSIONS]].close:
                entry["rs"] = base / sbars[ordered[n - RS_SESSIONS]].close - 1
            for h in HORIZONS:
                if n + h < len(ordered) and base:
                    entry[f"fwd{h}"] = sbars[ordered[n + h]].close / base - 1
            returns[day] = entry
        price_ret[sid] = returns

    by_date: dict[date, list[int]] = defaultdict(list)
    for sid, per_day in series.items():
        for day in per_day:
            by_date[day].append(sid)

    out: list[SignalRow] = []
    for day in sorted(by_date):
        sids = by_date[day]
        rs = _percentile_ranks(
            {s: price_ret[s][day]["rs"] for s in sids if "rs" in price_ret[s].get(day, {})}
        )
        means: dict[int, float | None] = {}
        for h in HORIZONS:
            vals = [
                price_ret[s][day][f"fwd{h}"] for s in sids if f"fwd{h}" in price_ret[s].get(day, {})
            ]
            means[h] = sum(vals) / len(vals) if vals else None
        for sid in sorted(sids, key=lambda s: symbols.get(s, "")):
            signals = compute_signals(series[sid][day])
            signals["relative_strength"] = rs.get(sid)
            excess = {}
            for h in HORIZONS:
                fwd = price_ret[sid].get(day, {}).get(f"fwd{h}")
                mean = means[h]
                excess[h] = fwd - mean if fwd is not None and mean is not None else None
            out.append(
                SignalRow(
                    security_id=sid,
                    symbol=symbols.get(sid, ""),
                    session=day,
                    signals=signals,
                    fwd_excess_10=excess[10],
                    fwd_excess_20=excess[20],
                )
            )
    return out
