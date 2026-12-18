"""Causal 20-close Bollinger bands and completed-candle pullback evidence."""

from statistics import fmean, pstdev

from .contracts import FeatureBar, FeatureValue
from .trend import missing, ready


def bollinger(prices: list[FeatureBar]) -> dict[str, FeatureValue]:
    """Consume an ascending, contiguous valid-price segment in either timeframe.

    Each touch uses its own candle's bands, including that candle's close.
    The two-candle touch window comprises the latest and previous completed bars.
    Follow-through must occur strictly after a touch; a touch candle cannot
    confirm itself. The most recent qualifying follow-through takes precedence
    over an unconfirmed touch on the latest candle.
    """
    count = len(prices)
    names = (
        "bb_middle20",
        "bb_upper20",
        "bb_lower20",
        "bb_percent_b",
        "bb_bandwidth_pct",
        "bollinger_pullback",
    )
    if count < 20:
        return {name: missing(count, 20) for name in names}
    closes: list[float] = []
    for bar in prices:
        assert bar.close is not None
        closes.append(bar.close)

    def bands(index: int) -> tuple[float, float, float]:
        window = closes[index - 19 : index + 1]
        middle = fmean(window)
        deviation = 2 * pstdev(window)
        return middle, middle + deviation, middle - deviation

    middle, upper, lower = bands(count - 1)
    close = closes[-1]
    out = {
        "bb_middle20": ready(middle, count, 20),
        "bb_upper20": ready(upper, count, 20),
        "bb_lower20": ready(lower, count, 20),
        "bb_percent_b": (
            ready((close - lower) / (upper - lower), count, 20)
            if upper > lower
            else missing(count, 20, "ZERO_RANGE", "UNDEFINED")
        ),
        "bb_bandwidth_pct": (
            ready(100 * (upper - lower) / middle, count, 20)
            if middle != 0
            else missing(count, 20, "ZERO_DENOMINATOR", "UNDEFINED")
        ),
    }
    touch_index = None
    touch_midpoint = None
    follow_through = False
    for index in range(max(19, count - 2), count):
        candle = prices[index]
        assert candle.low is not None and candle.high is not None
        dated_lower = bands(index)[2]
        if candle.low > dated_lower or closes[index] < dated_lower:
            continue
        midpoint = (candle.high + candle.low) / 2
        latest = prices[-1]
        assert latest.open is not None
        confirms = index < count - 1 and close > latest.open and close > midpoint
        if confirms or not follow_through:
            touch_index, touch_midpoint, follow_through = index, midpoint, confirms
    out["bollinger_pullback"] = ready(
        {
            "lower_half": close <= middle,
            "rejection": True if touch_index is not None else None if count == 20 else False,
            "follow_through": None if count == 20 else follow_through,
            "touch_session": (
                prices[touch_index].session_date.isoformat() if touch_index is not None else None
            ),
            "touch_age": count - 1 - touch_index if touch_index is not None else None,
            "touch_midpoint": touch_midpoint,
            "bands_known": True,
            "close": close,
            "middle": middle,
            "upper": upper,
            "lower": lower,
        },
        count,
        20,
    )
    return out
