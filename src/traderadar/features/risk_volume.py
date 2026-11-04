"""Ranges, sample realized volatility and unchanged provider-volume measures."""

from math import log, sqrt
from statistics import fmean, stdev
from typing import cast

from .contracts import FeatureBar, FeatureConfig, FeatureValue
from .momentum import event, wilder
from .trend import missing, ready


def risk_volume(
    prices: list[FeatureBar],
    volumes: list[FeatureBar],
    joint: list[FeatureBar],
    config: FeatureConfig,
) -> dict[str, FeatureValue]:
    out: dict[str, FeatureValue] = {}
    closes = [float(b.close) for b in prices if b.close is not None]
    n = len(prices)
    tr = [
        max(
            cast(float, b.high) - cast(float, b.low),
            abs(cast(float, b.high) - c),
            abs(cast(float, b.low) - c),
        )
        for c, b in zip(closes, prices[1:])
    ]
    atr = wilder(tr, 14)
    out["true_range"] = ready(tr[-1], n, 2) if tr else missing(n, 2)
    out["atr14"] = (
        ready(atr[-1], n, 15, (n - 15, (13 / 14) ** (n - 15))) if n >= 15 else missing(n, 15)
    )
    out["atr_pct"] = (
        ready(100 * cast(float, atr[-1]) / closes[-1], n, 15, (n - 15, (13 / 14) ** (n - 15)))
        if n >= 15
        else missing(n, 15)
    )
    if n >= 2:
        b = prices[-1]
        assert b.open is not None and b.high is not None and b.low is not None
        out["return_pct"] = ready(100 * (closes[-1] / closes[-2] - 1), n, 2)
        out["gap_pct"] = ready(100 * (b.open / closes[-2] - 1), n, 2)
        prior_atr = atr[-2] if n >= 16 else None
        for key, numerator in [
            ("gap_atr", b.open - closes[-2]),
            ("move_atr", closes[-1] - closes[-2]),
            ("body_atr", closes[-1] - b.open),
            ("range_atr", b.high - b.low),
        ]:
            out[key] = (
                ready(numerator / prior_atr, n, 16, (n - 16, (13 / 14) ** (n - 16)))
                if prior_atr
                else missing(
                    n,
                    16,
                    "ZERO_DENOMINATOR" if prior_atr == 0 else "INSUFFICIENT_HISTORY",
                    "UNDEFINED" if prior_atr == 0 else "WARMUP",
                )
            )
    else:
        for key in ("return_pct", "gap_pct", "gap_atr", "move_atr", "body_atr", "range_atr"):
            out[key] = missing(n, 2 if key.endswith("pct") else 16)
    logs = [log(b / a) for a, b in zip(closes, closes[1:])]
    annualization = 252 if config.timeframe == "1d" else 52
    out["rv_annualization"] = ready(annualization, n)
    for period in (20, 60):
        out[f"rv{period}"] = (
            ready(stdev(logs[-period:]) * sqrt(annualization) * 100, n, period + 1)
            if len(logs) >= period
            else missing(n, period + 1)
        )
    v = [b.volume for b in volumes if b.volume is not None]
    for period in (20, 30):
        out[f"volume_avg{period}"] = (
            ready(fmean(v[-period:]), len(v), period)
            if len(v) >= period
            else missing(len(v), period)
        )
        baseline = fmean(v[-period - 1 : -1]) if len(v) > period else None
        out[f"rvol{period}_baseline"] = (
            ready(baseline, len(v), period + 1)
            if baseline is not None
            else missing(len(v), period + 1)
        )
        out[f"rvol{period}"] = (
            ready(v[-1] / baseline, len(v), period + 1)
            if baseline
            else missing(
                len(v),
                period + 1,
                "ZERO_DENOMINATOR" if baseline == 0 else "INSUFFICIENT_HISTORY",
                "UNDEFINED" if baseline == 0 else "WARMUP",
            )
        )
        if any(b.splits not in (0, 1) for b in volumes[-period - 1 :]):
            for key in (f"volume_avg{period}", f"rvol{period}", f"rvol{period}_baseline"):
                out[key].warnings.append("VOLUME_ACTION_BASIS_UNVERIFIED")
    cmf: list[float | None] = []
    period = config.cmf_period
    for i in range(len(joint)):
        window = joint[max(0, i - period + 1) : i + 1]
        if len(window) < period:
            cmf.append(None)
            continue
        total = sum((b.volume for b in window if b.volume is not None), 0.0)
        flow = 0.0
        for b in window:
            assert b.high is not None and b.low is not None and b.close is not None
            assert b.volume is not None
            flow += (
                0 if b.high == b.low else (2 * b.close - b.high - b.low) / (b.high - b.low)
            ) * b.volume
        cmf.append(flow / total if total else None)
    out["cmf"] = (
        ready(cmf[-1], len(joint), period)
        if cmf and cmf[-1] is not None
        else missing(
            len(joint),
            period,
            "ZERO_DENOMINATOR" if len(joint) >= period else "INSUFFICIENT_HISTORY",
            "UNDEFINED" if len(joint) >= period else "WARMUP",
        )
    )
    if any(b.high == b.low for b in joint[-period:]):
        out["cmf"].warnings.append("ZERO_RANGE_NEUTRAL")
    if any(b.splits not in (0, 1) for b in joint[-period:]):
        out["cmf"].warnings.append("VOLUME_ACTION_BASIS_UNVERIFIED")
    out["cmf_change"] = (
        ready(cmf[-1] - cmf[-2], len(joint), period + 1)
        if len(cmf) >= 2 and cmf[-1] is not None and cmf[-2] is not None
        else missing(len(joint), period + 1)
    )
    if cmf:
        event(cmf, [0.0] * len(cmf), [b.session_date for b in joint], "cmf_zero_cross", out)
    else:
        for key in (
            "cmf_zero_cross",
            "cmf_zero_cross_session",
            "cmf_zero_cross_age",
            "cmf_zero_cross_last_direction",
        ):
            out[key] = missing(0, period + 1)
    return out
