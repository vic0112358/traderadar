"""Wilder momentum and causal, selected-timeframe event history."""

from datetime import date
from statistics import fmean
from typing import Any

from .contracts import FeatureValue
from .trend import ema, missing, ready


def wilder(values: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if len(values) >= period:
        out[period - 1] = prior = fmean(values[:period])
        for i in range(period, len(values)):
            prior = (prior * (period - 1) + values[i]) / period
            out[i] = prior
    return out


def event(
    series: list[float | None],
    other: list[float | None],
    dates: list[date],
    name: str,
    out: dict[str, FeatureValue],
) -> None:
    last: tuple[int, str] | None = None
    current = None
    for i in range(1, len(series)):
        a, b, c, d = series[i - 1], other[i - 1], series[i], other[i]
        if any(x is None for x in (a, b, c, d)):
            last = None
            continue
        assert a is not None and b is not None and c is not None and d is not None
        cross = "BULLISH" if a <= b and c > d else "BEARISH" if a >= b and c < d else None
        if cross:
            last = i, cross
        if i == len(series) - 1:
            current = cross
    count = len(series)
    valid = count > 1 and all(v is not None for v in (series[-2], series[-1], other[-2], other[-1]))
    out[name] = ready(current, count) if valid else missing(count, count + 1)
    evidence: dict[str, Any] | None = (
        {
            "session": dates[last[0]].isoformat(),
            "known_at": dates[last[0]].isoformat(),
            "direction": last[1],
            "age_sessions": count - 1 - last[0],
            "k": series[last[0]],
            "d": other[last[0]],
        }
        if last
        else None
    )
    for suffix, value in (
        ("_session", evidence["session"] if evidence else None),
        ("_age", evidence["age_sessions"] if evidence else None),
        ("_last_direction", evidence["direction"] if evidence else None),
        ("_event", evidence),
    ):
        out[name + suffix] = ready(value, count) if valid else missing(count, count + 1)
    if name == "stochrsi_cross":
        location = (
            "OVERSOLD"
            if evidence and max(evidence["k"], evidence["d"]) < 20
            else "OVERBOUGHT"
            if evidence and min(evidence["k"], evidence["d"]) > 80
            else "MIDDLE"
            if evidence
            else None
        )
        if evidence:
            evidence["location"] = location
        out[name + "_last_location"] = (
            ready(location, count) if valid else missing(count, count + 1)
        )
        out[name + "_last_values"] = ready(evidence, count) if valid else missing(count, count + 1)
        out["stochrsi_kd_event"] = out[name + "_event"].model_copy(deep=True)
    if name == "stochrsi_cross20":
        out["stochrsi_k20_event"] = out[name + "_event"].model_copy(deep=True)


def momentum(closes: list[float], dates: list[date]) -> dict[str, FeatureValue]:
    n = len(closes)
    out: dict[str, FeatureValue] = {}
    changes = [b - a for a, b in zip(closes, closes[1:])]
    gains = wilder([max(x, 0) for x in changes], 14)
    losses = wilder([max(-x, 0) for x in changes], 14)
    rsi: list[float | None] = [None]
    for gain, loss in zip(gains, losses):
        rsi.append(
            None
            if gain is None or loss is None
            else 50
            if gain == loss == 0
            else 100
            if loss == 0
            else 100 - 100 / (1 + gain / loss)
        )
    seed = (max(0, n - 15), (13 / 14) ** max(0, n - 15))
    out["rsi14"] = ready(rsi[-1], n, 15, seed) if n >= 15 else missing(n, 15)
    if n >= 15 and gains[-1] == losses[-1] == 0:
        out["rsi14"].warnings.append("FLAT_INPUT")
    for offset, suffix in ((1, "previous"), (2, "previous2")):
        required = 15 + offset
        out[f"rsi14_{suffix}"] = (
            ready(
                rsi[-1 - offset],
                n,
                required,
                (max(0, n - required), (13 / 14) ** max(0, n - required)),
            )
            if n >= required
            else missing(n, required)
        )
    raw: list[float | None] = []
    for i in range(n):
        window = rsi[max(0, i - 13) : i + 1]
        good = [v for v in window if v is not None]
        raw.append(
            100 * (good[-1] - min(good)) / (max(good) - min(good))
            if len(good) == 14 and max(good) > min(good)
            else None
        )

    def sma3(series: list[float | None]) -> list[float | None]:
        return [
            fmean([v for v in series[i - 2 : i + 1] if v is not None])
            if i >= 2 and all(v is not None for v in series[i - 2 : i + 1])
            else None
            for i in range(n)
        ]

    k = sma3(raw)
    d = sma3(k)
    for key, vals, required in [
        ("stochrsi14", raw, 28),
        ("stochrsi_k3", k, 30),
        ("stochrsi_d3", d, 32),
    ]:
        out[key] = (
            ready(vals[-1], n, required, (max(0, n - required), (13 / 14) ** max(0, n - required)))
            if vals[-1] is not None
            else missing(
                n,
                required,
                "ZERO_RANGE" if n >= required else "INSUFFICIENT_HISTORY",
                "UNDEFINED" if n >= required else "WARMUP",
            )
        )
    out["stochrsi_k3_previous"] = (
        ready(k[-2], n, 31) if n > 1 and k[-2] is not None else missing(n, 31)
    )
    out["previous_stochrsi_k"] = out["stochrsi_k3_previous"].model_copy(deep=True)
    out["stochrsi_k"] = out["stochrsi_k3"].model_copy(deep=True)
    out["stochrsi_d"] = out["stochrsi_d3"].model_copy(deep=True)
    event(k, d, dates, "stochrsi_cross", out)
    for threshold in (20, 80):
        event(k, [float(threshold)] * n, dates, f"stochrsi_cross{threshold}", out)
    out["stochrsi_cross_location"] = ready(
        "OVERSOLD"
        if k[-1] is not None and d[-1] is not None and max(k[-1], d[-1]) < 20
        else "OVERBOUGHT"
        if k[-1] is not None and d[-1] is not None and min(k[-1], d[-1]) > 80
        else "MIDDLE"
        if k[-1] is not None and d[-1] is not None
        else None,
        n,
    )
    e12, e26 = ema(closes, 12), ema(closes, 26)
    line = [a - b if a is not None and b is not None else None for a, b in zip(e12, e26)]
    valid_line = [v for v in line if v is not None]
    signal = [None] * min(25, n) + ema(valid_line, 9)
    hist = [a - b if a is not None and b is not None else None for a, b in zip(line, signal)]
    line_weight = max((11 / 13) ** max(0, n - 12), (25 / 27) ** max(0, n - 26))
    for key, vals, required in [
        ("macd_line", line, 26),
        ("macd_signal", signal, 34),
        ("macd_histogram", hist, 34),
    ]:
        weight = (
            max((25 / 27) ** max(0, n - 34), 0.8 ** max(0, n - 34))
            if required == 34
            else line_weight
        )
        out[key] = (
            ready(vals[-1], n, required, (max(0, n - required), weight))
            if vals[-1] is not None
            else missing(n, required)
        )
    for offset, suffix in ((1, "previous"), (2, "previous2")):
        required = 34 + offset
        out[f"macd_histogram_{suffix}"] = (
            ready(
                hist[-1 - offset],
                n,
                required,
                (
                    max(0, n - required),
                    max((25 / 27) ** max(0, n - required), 0.8 ** max(0, n - required)),
                ),
            )
            if n >= required
            else missing(n, required)
        )
    event(line, signal, dates, "macd_signal_cross", out)
    event(line, [0.0] * n, dates, "macd_zero_cross", out)
    out["macd_histogram_change"] = (
        ready(hist[-1] - hist[-2], n, 35, (n - 35, max((25 / 27) ** (n - 35), 0.8 ** (n - 35))))
        if n >= 35 and hist[-1] is not None and hist[-2] is not None
        else missing(n, 35)
    )
    return out
