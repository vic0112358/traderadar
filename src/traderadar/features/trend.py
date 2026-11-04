"""SMA-seeded exponential means and daily trend/location facts."""

from math import isfinite
from statistics import fmean
from typing import Literal

from .contracts import FeatureValue


def ready(
    value: object, count: int, required: int = 1, seed: tuple[int, float] | None = None
) -> FeatureValue:
    if isinstance(value, float) and not isfinite(value):
        return missing(count, required, "ZERO_DENOMINATOR", "UNDEFINED")
    result = FeatureValue(value=value, status="READY", available_bars=count, required_bars=required)
    if seed:
        result.seed_updates, result.seed_weight = seed
        result.mature = seed[1] <= 0.05
        if not result.mature:
            result.warnings.append("SEED_SENSITIVE")
    return result


def missing(
    count: int,
    required: int,
    reason: str = "INSUFFICIENT_HISTORY",
    status: Literal["READY", "WARMUP", "MISSING_INPUT", "INVALID_INPUT", "UNDEFINED"] = "WARMUP",
) -> FeatureValue:
    return FeatureValue(
        status=status, reasons=[reason], required_bars=required, available_bars=count
    )


def ema(values: list[float], period: int) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    if len(values) < period:
        return result
    result[period - 1] = previous = fmean(values[:period])
    alpha = 2 / (period + 1)
    for i in range(period, len(values)):
        previous = alpha * values[i] + (1 - alpha) * previous
        result[i] = previous
    return result


def slope(values: list[float]) -> float:
    center = (len(values) - 1) / 2
    return sum((i - center) * x for i, x in enumerate(values)) / sum(
        (i - center) ** 2 for i in range(len(values))
    )


def trend(closes: list[float]) -> dict[str, FeatureValue]:
    count = len(closes)
    out: dict[str, FeatureValue] = {}
    means: list[float] = []
    for n in (20, 50, 100, 200):
        key = f"ema{n}"
        series = ema(closes, n)
        available = [v for v in series if v is not None]
        seed = (max(0, count - n), (1 - 2 / (n + 1)) ** max(0, count - n))
        if not available:
            for suffix in (
                "",
                "_distance_pct",
                "_distance_change",
                "_approach_velocity",
                "_approach",
                "_side",
                "_side_cross",
                "_price_above",
                "_slope5",
                "_slope10",
                "_distance_slope5",
                "_distance_slope10",
            ):
                out[key + suffix] = missing(count, n)
            continue
        current = available[-1]
        means.append(current)
        distances = [100 * (c - e) / e for c, e in zip(closes[n - 1 :], available)]
        out[key] = ready(current, count, n, seed)
        out[key + "_distance_pct"] = ready(distances[-1], count, n, seed)
        out[key + "_side"] = ready(
            "ABOVE" if distances[-1] > 0 else "BELOW" if distances[-1] < 0 else "AT", count, n, seed
        )
        out[key + "_price_above"] = ready(closes[-1] > current, count, n, seed)
        if len(available) > 1:
            pair_seed = (max(0, count - n - 1), (1 - 2 / (n + 1)) ** max(0, count - n - 1))
            velocity = abs(distances[-2]) - abs(distances[-1])
            out[key + "_distance_change"] = ready(
                distances[-1] - distances[-2], count, n + 1, pair_seed
            )
            out[key + "_approach_velocity"] = ready(velocity, count, n + 1, pair_seed)
            out[key + "_approach"] = ready(
                "APPROACHING" if velocity > 0 else "RECEDING" if velocity < 0 else "UNCHANGED",
                count,
                n + 1,
                pair_seed,
            )
            cross = (
                "ABOVE"
                if distances[-2] <= 0 < distances[-1]
                else "BELOW"
                if distances[-2] >= 0 > distances[-1]
                else None
            )
            out[key + "_side_cross"] = ready(cross, count, n + 1, pair_seed)
        else:
            for suffix in ("_distance_change", "_approach_velocity", "_approach", "_side_cross"):
                out[key + suffix] = missing(count, n + 1)
        for k in (5, 10):
            for suffix, vals, normalize in (
                ("_slope", available, True),
                ("_distance_slope", distances, False),
            ):
                out[key + suffix + str(k)] = (
                    ready(
                        slope(vals[-k:]) * (100 / fmean(vals[-k:]) if normalize else 1),
                        count,
                        n + k - 1,
                        (max(0, count - n - k + 1), (1 - 2 / (n + 1)) ** max(0, count - n - k + 1)),
                    )
                    if len(vals) >= k
                    else missing(count, n + k - 1)
                )
    out["ema_ordering"] = (
        ready(
            "BULLISH"
            if all(a > b for a, b in zip(means, means[1:]))
            else "BEARISH"
            if all(a < b for a, b in zip(means, means[1:]))
            else "MIXED",
            count,
            200,
            (max(0, count - 200), (1 - 2 / 201) ** max(0, count - 200)),
        )
        if len(means) == 4
        else missing(count, 200)
    )
    return out
