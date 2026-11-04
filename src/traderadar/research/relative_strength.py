"""Aligned n+1 session returns, independent completed-week returns, explicit mappings."""

from collections.abc import Sequence
from datetime import date, datetime, timedelta

from traderadar.features.contracts import FeatureBar
from traderadar.market.calendar import MarketCalendar, NYSECalendar

from .benchmarks import resolve_mapping
from .common import prefix
from .contracts import (
    BenchmarkMapping,
    Metric,
    RelativeStrengthSnapshot,
    ShadowConfig,
    fingerprint,
    ready,
    unknown,
)
from .regimes import direction


def period_return(bars: Sequence[FeatureBar], dates: list[date], basis: str) -> Metric:
    if not dates:
        return unknown("INSUFFICIENT_HISTORY")
    selected = [b for b in bars if dates[0] <= b.session_date <= dates[-1]]
    if [b.session_date for b in selected] != dates:
        return unknown("MISSING_ALIGNED_SESSION")
    if any(b.price_basis != basis for b in selected):
        return unknown("PRICE_BASIS_MISMATCH", "INVALID_INPUT")
    if any(b.close is None or b.close <= 0 for b in selected):
        return unknown("INVALID_CLOSE", "INVALID_INPUT")
    from math import isfinite

    if not all(b.close is not None and isfinite(b.close) for b in selected):
        return unknown("INVALID_CLOSE", "INVALID_INPUT")
    first_close, last_close = selected[0].close, selected[-1].close
    assert first_close is not None and last_close is not None
    return ready(last_close / first_close - 1, dates[0], dates[-1])


def excess(subject: Metric, benchmark: Metric) -> Metric:
    if subject.status != "READY":
        return subject
    if benchmark.status != "READY":
        return benchmark
    assert subject.value is not None and benchmark.value is not None
    return ready(subject.value - benchmark.value, subject.start, subject.end)


def completed_week_dates(calendar: MarketCalendar, first: date, decision: date) -> list[date]:
    result = []
    start = first - timedelta(days=first.weekday())
    while start <= decision:
        week = calendar.sessions(start, start + timedelta(days=6))
        if week and week[-1] <= decision:
            result.append(week[-1])
        start += timedelta(days=7)
    return result


def compute_relative_context(
    subject_bars: Sequence[FeatureBar],
    benchmark_bars: dict[int, Sequence[FeatureBar]],
    mapping: Sequence[BenchmarkMapping],
    cutoff: datetime,
    *,
    run_id: str,
    observation_id: int | str,
    security_id: int,
    decision_session: date,
    asset_type: str = "UNKNOWN",
    in_setup_pullback: bool = False,
    subject_weekly: Sequence[FeatureBar] = (),
    benchmark_weekly: dict[int, Sequence[FeatureBar]] | None = None,
    mapping_version: str | None = None,
    config: ShadowConfig | None = None,
    calendar: MarketCalendar | None = None,
    reconstructed: bool = True,
) -> RelativeStrengthSnapshot:
    config, calendar = config or ShadowConfig(), calendar or NYSECalendar()
    subject = prefix(subject_bars, decision_session, cutoff=cutoff, reconstructed=reconstructed)
    benchmark_weekly = benchmark_weekly or {}
    basis = subject[-1].price_basis if subject else "UNKNOWN"
    roles = ("market", "sector", "comparable")
    resolved = {
        r: resolve_mapping(
            mapping, security_id, r, asset_type, decision_session, cutoff, mapping_version
        )
        for r in roles
    }
    local = {
        r: prefix(
            benchmark_bars.get(m.benchmark_id, ()),
            decision_session,
            cutoff=cutoff,
            reconstructed=reconstructed,
        )
        if m
        else []
        for r, m in resolved.items()
    }
    # Only dependencies actually available at this decision enter its immutable fingerprint.
    metrics: dict[str, Metric] = {}
    market_role = (
        "market" if resolved["market"] else "comparable" if asset_type == "ETF" else "market"
    )
    for n in config.daily_windows:
        expected = calendar.sessions(
            decision_session - timedelta(days=n * 3 + 30), decision_session
        )
        dates = expected[-n - 1 :] if len(expected) >= n + 1 else []
        subject_return = period_return(subject, dates, basis)
        metrics[f"return_{n}"] = subject_return
        for role in roles:
            benchmark_return = (
                period_return(local[role], dates, basis)
                if resolved[role]
                else unknown(f"{role.upper()}_MAPPING_UNAVAILABLE")
            )
            metrics[f"{role}_return_{n}"] = benchmark_return
            metrics[f"{role}_excess_{n}"] = excess(subject_return, benchmark_return)
        if market_role == "comparable":
            metrics[f"market_return_{n}"] = metrics[f"comparable_return_{n}"]
            metrics[f"market_excess_{n}"] = metrics[f"comparable_excess_{n}"]
    metrics["pullback_relative_resilience_5"] = (
        metrics.get("market_excess_5", unknown("WINDOW_NOT_CONFIGURED"))
        if in_setup_pullback
        else unknown("OUTSIDE_EXISTING_SETUP_PULLBACK", "UNDEFINED")
    )
    # Weekly inputs must be actual independent weekly bars, and partial weeks are removed.
    weekly = prefix(subject_weekly, decision_session, cutoff=cutoff, reconstructed=reconstructed)
    earliest = min((b.session_date for b in weekly), default=decision_session)
    completed = completed_week_dates(calendar, earliest, decision_session)
    weekly = [b for b in weekly if b.timeframe == "1w" and b.session_date in completed]
    m = resolved[market_role]
    bw = prefix(
        benchmark_weekly.get(m.benchmark_id, ()) if m else (),
        decision_session,
        cutoff=cutoff,
        reconstructed=reconstructed,
    )
    bw = [b for b in bw if b.timeframe == "1w" and b.session_date in completed]
    for n in config.weekly_windows:
        dates = completed[-n - 1 :] if len(completed) >= n + 1 else []
        sr = period_return(weekly, dates, basis)
        br = period_return(bw, dates, basis) if m else unknown("MARKET_MAPPING_UNAVAILABLE")
        metrics[f"weekly_return_{n}"] = sr
        metrics[f"weekly_market_return_{n}"] = br
        metrics[f"weekly_market_excess_{n}"] = excess(sr, br)
    regimes = {
        "market_direction_20": direction(
            metrics.get("market_return_20", unknown("WINDOW_NOT_CONFIGURED"))
        ),
        "sector_direction_20": direction(
            metrics.get("sector_return_20", unknown("WINDOW_NOT_CONFIGURED"))
        ),
        "weekly_direction_12": direction(
            metrics.get("weekly_market_return_12", unknown("WINDOW_NOT_CONFIGURED"))
        ),
    }
    available_mappings = tuple(m for m in resolved.values() if m)
    observed = max((b.fetched_at for b in subject if b.fetched_at), default=None)
    return RelativeStrengthSnapshot(
        run_id=run_id,
        observation_id=observation_id,
        security_id=security_id,
        decision_session=decision_session,
        price_basis=basis,
        configuration_fingerprint=fingerprint(config),
        input_fingerprint=fingerprint(
            [subject, local, available_mappings, weekly, bw, in_setup_pullback]
        ),
        availability_cutoff=cutoff,
        input_observed_at=observed,
        reconstructed=reconstructed,
        mappings=available_mappings,
        metrics=metrics,
        regimes=regimes,
        week_end=completed[-1] if completed else None,
        coverage={
            "ready_fields": sum(m.status == "READY" for m in metrics.values()),
            "total_fields": len(metrics),
            "asset_type": asset_type,
            "dividends_included": False,
            "comparison_basis": "arithmetic_return_difference",
        },
    )
