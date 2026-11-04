"""Compose deterministic dated snapshots, without storage, clocks or providers."""

import hashlib
import json
from collections.abc import Sequence
from datetime import date
from math import isfinite
from typing import Any

from traderadar.market.calendar import MarketCalendar, NYSECalendar

from .bollinger import bollinger
from .contracts import FeatureBar, FeatureConfig, FeatureSnapshot
from .entry_timing import entry_timing
from .inputs import prepare_inputs
from .levels import levels
from .momentum import momentum
from .risk_volume import risk_volume
from .setup_context import setup_context
from .smc import smc
from .trend import missing, ready, trend


def configuration_fingerprint(config: FeatureConfig) -> str:
    return hashlib.sha256(config.model_dump_json().encode()).hexdigest()


def _source(bar: FeatureBar) -> dict[str, Any]:
    data = bar.model_dump(
        mode="json", exclude={"fetched_at", "source_days", "adjusted_close", "receipt_id"}
    )
    data["source_days"] = [_source(b) for b in bar.source_days]
    for key, value in data.items():
        if isinstance(value, float) and not isfinite(value):
            data[key] = "NONFINITE:" + str(value)
    return data


def _fingerprints(
    bars: Sequence[FeatureBar],
    config: FeatureConfig,
    daily_bars: Sequence[FeatureBar] | None = None,
    calendar: MarketCalendar | None = None,
) -> list[str]:
    digest = hashlib.sha256((configuration_fingerprint(config) + "XNYS").encode())
    results = []
    daily_index = 0
    previous_date = None
    calendar = calendar or NYSECalendar()
    for bar in bars:
        start = previous_date or (bar.week_start or bar.session_date)
        schedule = calendar.sessions(start, bar.session_date)
        digest.update(json.dumps([d.isoformat() for d in schedule]).encode())
        previous_date = bar.session_date
        while daily_bars is not None and daily_index < len(daily_bars):
            daily = daily_bars[daily_index]
            if daily.session_date > bar.session_date:
                break
            digest.update(b"daily:")
            digest.update(json.dumps(_source(daily), sort_keys=True, allow_nan=False).encode())
            digest.update(b"\n")
            daily_index += 1
        digest.update(json.dumps(_source(bar), sort_keys=True, allow_nan=False).encode())
        digest.update(b"\n")
        results.append(digest.hexdigest())
    return results


def input_fingerprint(
    bars: Sequence[FeatureBar],
    config: FeatureConfig,
    *,
    daily_bars: Sequence[FeatureBar] | None = None,
    calendar: MarketCalendar | None = None,
) -> str:
    fingerprints = _fingerprints(bars, config, daily_bars, calendar)
    return fingerprints[-1] if fingerprints else configuration_fingerprint(config)


def compute_series(
    bars: Sequence[FeatureBar],
    config: FeatureConfig,
    *,
    calendar: MarketCalendar | None = None,
    output_dates: set[date] | None = None,
    daily_bars: Sequence[FeatureBar] | None = None,
) -> list[FeatureSnapshot]:
    prepared = prepare_inputs(bars, config, calendar)
    fingerprints = _fingerprints(bars, config, daily_bars, calendar)
    config_fingerprint = configuration_fingerprint(config)
    snapshots: list[FeatureSnapshot] = []
    prices: list[FeatureBar] = []
    volumes: list[FeatureBar] = []
    joint: list[FeatureBar] = []
    daily: list[FeatureBar] = []
    for i, p in enumerate(prepared):
        bar = p.bar
        if p.gap or not p.price_valid:
            prices = []
        if p.gap or not p.volume_valid:
            volumes = []
        if p.gap or not p.price_valid or not p.volume_valid:
            joint = []
        if p.price_valid:
            prices.append(bar)
        if p.volume_valid:
            volumes.append(bar)
        if p.price_valid and p.volume_valid:
            joint.append(bar)
        daily.extend(bar.source_days if config.timeframe == "1w" else [bar])
        if output_dates is not None and bar.session_date not in output_dates:
            continue
        closes = [float(b.close) for b in prices if b.close is not None]
        values = risk_volume(prices, volumes, joint, config)
        if prices:
            values.update(momentum(closes, [b.session_date for b in prices]))
            if config.timeframe == "1d":
                values.update(trend(closes))
        else:
            empty_momentum = momentum([1.0], [bar.session_date])
            values.update(
                {
                    k: missing(
                        0,
                        v.required_bars,
                        p.price_reason or "MISSING_PRICE",
                        "INVALID_INPUT" if p.price_reason != "MISSING_PRICE" else "MISSING_INPUT",
                    )
                    for k, v in empty_momentum.items()
                }
            )
            if config.timeframe == "1d":
                values.update(
                    {
                        k: missing(
                            0, v.required_bars, p.price_reason or "MISSING_PRICE", "INVALID_INPUT"
                        )
                        for k, v in trend([]).items()
                    }
                )
        atr_value = values["atr14"].value
        period_days = (
            [b for b in daily_bars if b.session_date <= bar.session_date]
            if daily_bars is not None
            else daily
        )
        values.update(levels(prices, period_days, config, atr_value, calendar))
        values.update(smc(prices, config))
        values.update(bollinger(prices))
        position = values["range_position"]
        values["smc_range_position"] = (
            ready(position.value / 100, len(prices))
            if position.value is not None
            else position.model_copy()
        )
        if config.timeframe == "1d":
            values.update(setup_context(prices, config, values))
            values.update(entry_timing(prices, config, values))
        for name in ("open", "high", "low", "close", "volume"):
            val = getattr(bar, name)
            valid = p.volume_valid if name == "volume" else p.price_valid
            values[name] = (
                ready(val, 1)
                if valid
                else missing(
                    0,
                    1,
                    (p.volume_reason if name == "volume" else p.price_reason) or "INVALID_INPUT",
                    "MISSING_INPUT" if val is None else "INVALID_INPUT",
                )
            )
        values["raw_ohlcv"] = ready(
            {
                k: (
                    getattr(bar, k)
                    if getattr(bar, k) is None or isfinite(getattr(bar, k))
                    else None
                )
                for k in ("open", "high", "low", "close", "volume")
            },
            1,
        )
        for name, value in values.items():
            independent_volume = name.startswith(("volume_avg", "rvol"))
            invalid_reason = p.volume_reason if independent_volume else p.price_reason
            if name.startswith("cmf"):
                invalid_reason = p.price_reason or p.volume_reason
            if invalid_reason and value.value is None:
                value.status = (
                    "MISSING_INPUT" if invalid_reason.startswith("MISSING") else "INVALID_INPUT"
                )
                value.reasons = [invalid_reason]
        observed = max(
            (b.fetched_at for b in bars[: i + 1] if b.fetched_at is not None), default=None
        )
        snapshots.append(
            FeatureSnapshot(
                provider=bar.provider,
                timeframe=config.timeframe,
                session_date=bar.session_date,
                calculation_version=config.calculation_version,
                adjustment_version=config.adjustment_version,
                configuration_fingerprint=config_fingerprint,
                input_fingerprint=fingerprints[i],
                source_segment_start=p.segment_start,
                source_observed_at=observed,
                source_receipt_ids=sorted(
                    {
                        source.receipt_id
                        for dependency in bars[: i + 1]
                        for source in (dependency.source_days or [dependency])
                        if source.receipt_id is not None
                    }
                ),
                values=values,
                provenance=dict(
                    price_basis=config.adjustment_version,
                    volume_basis="PROVIDER_VOLUME_V1",
                    segment_start=p.segment_start.isoformat() if p.segment_start else None,
                    interior_gap=p.gap,
                    coverage_start=bars[0].session_date.isoformat(),
                    coverage_end=bar.session_date.isoformat(),
                    historical_gaps=[
                        x.bar.session_date.isoformat() for x in prepared[: i + 1] if x.gap
                    ],
                    price_input_count=p.price_count,
                    volume_input_count=p.volume_count,
                    joint_input_count=p.joint_count,
                    source_days=[b.session_date.isoformat() for b in bar.source_days],
                    week_start=bar.week_start.isoformat() if bar.week_start else None,
                    week_end=bar.week_end.isoformat() if bar.week_end else None,
                ),
            )
        )
    return snapshots
