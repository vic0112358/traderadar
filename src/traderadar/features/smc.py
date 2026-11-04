"""Causal structure replay over one contiguous valid price segment."""

from datetime import date
from typing import Any, NamedTuple

from .contracts import FeatureBar, FeatureConfig, FeatureValue
from .momentum import wilder
from .trend import missing, ready


class Price(NamedTuple):
    session_date: date
    open: float
    high: float
    low: float
    close: float


def valid_prices(prices: list[FeatureBar]) -> list[Price]:
    return [
        Price(b.session_date, float(b.open), float(b.high), float(b.low), float(b.close))
        for b in prices
        if b.open is not None and b.high is not None and b.low is not None and b.close is not None
    ]


def atr_series(prices: list[Price]) -> list[float | None]:
    ranges = [
        max(b.high - b.low, abs(b.high - a.close), abs(b.low - a.close))
        for a, b in zip(prices, prices[1:])
    ]
    result: list[float | None] = [None] if prices else []
    return result + wilder(ranges, 14)


def smc(prices: list[FeatureBar], config: FeatureConfig) -> dict[str, FeatureValue]:
    prices_valid = valid_prices(prices)
    return _smc(prices_valid, config)


def _smc(prices: list[Price], config: FeatureConfig) -> dict[str, FeatureValue]:
    n = len(prices)
    keys = (
        "smc_structure_bias",
        "smc_break_events",
        "smc_equal_levels",
        "smc_sweep_events",
        "smc_latest_break",
        "smc_latest_sweep",
    )
    if not prices:
        return {k: missing(0, config.pivot_left + config.pivot_right + 1) for k in keys}
    atrs: list[Any] = atr_series(prices)
    pivots: list[dict[str, Any]] = []
    groups: list[dict[str, Any]] = []
    breaks: list[dict[str, Any]] = []
    sweeps: list[dict[str, Any]] = []
    broken, swept = set(), set()
    bias = "UNKNOWN"
    left, right = config.pivot_left, config.pivot_right
    for i, bar in enumerate(prices):
        day = bar.session_date.isoformat()
        for event in breaks + sweeps:
            failed = (
                bar.close < event["level"]
                if event["direction"] == "BULLISH"
                else bar.close > event["level"]
            )
            if not event["invalidated"] and failed and day > event["event_session"]:
                event.update(invalidated=True, invalidation_session=day)
        # All levels in these lists were learned at a preceding close.
        for pivot in pivots:
            price, identity = pivot["price"], pivot["source_id"]
            direction = "BULLISH" if pivot["side"] == "high" else "BEARISH"
            crossing = i and (
                prices[i - 1].close <= price < bar.close
                if direction == "BULLISH"
                else prices[i - 1].close >= price > bar.close
            )
            if identity not in broken and crossing:
                kind = (
                    "INITIAL_BREAK"
                    if bias == "UNKNOWN"
                    else "BOS"
                    if bias == direction
                    else "CHOCH"
                )
                breaks.append(
                    dict(
                        direction=direction,
                        event_type=kind,
                        level=price,
                        pivot_ids=[identity],
                        origin_session=pivot["origin_session"],
                        known_at=pivot["known_at"],
                        event_session=day,
                        invalidated=False,
                        invalidation_session=None,
                    )
                )
                broken.add(identity)
                bias = direction
        for level in pivots + groups:
            price, identity = level["price"], level["source_id"]
            bullish = level["side"] == "low"
            reclaim = bar.low < price <= bar.close if bullish else bar.high > price >= bar.close
            if identity not in swept and reclaim:
                sweeps.append(
                    dict(
                        direction="BULLISH" if bullish else "BEARISH",
                        event_type="SWEEP_RECLAIM",
                        level=price,
                        pivot_ids=level["pivot_ids"],
                        origin_session=level["origin_session"],
                        known_at=level["known_at"],
                        event_session=day,
                        penetration=price - bar.low if bullish else bar.high - price,
                        reclaim_close=bar.close,
                        invalidated=False,
                        invalidation_session=None,
                    )
                )
                swept.add(identity)
        origin = i - right
        if origin < left:
            continue
        candidate = prices[origin]
        around = prices[origin - left : origin] + prices[origin + 1 : i + 1]
        for side in ("high", "low"):
            price = getattr(candidate, side)
            if not all(
                price > getattr(b, side) if side == "high" else price < getattr(b, side)
                for b in around
            ):
                continue
            identity = f"pivot_{side}_{candidate.session_date}"
            pivot = dict(
                source_id=identity,
                pivot_ids=[identity],
                side=side,
                price=price,
                origin_session=candidate.session_date.isoformat(),
                known_at=day,
            )
            if atrs[i]:
                for prior in pivots:
                    if (
                        prior["side"] == side
                        and abs(prior["price"] - price) <= config.smc_equal_tolerance_atr * atrs[i]
                    ):
                        ids = [prior["source_id"], identity]
                        groups.append(
                            dict(
                                source_id="equal_" + ":".join(ids),
                                pivot_ids=ids,
                                side=side,
                                price=(prior["price"] + price) / 2,
                                origin_session=prior["origin_session"],
                                known_at=day,
                                event_type="EQH" if side == "high" else "EQL",
                            )
                        )
            pivots.append(pivot)
    positions = {b.session_date.isoformat(): i for i, b in enumerate(prices)}
    for event in breaks + sweeps:
        event["age"] = n - 1 - positions[event["event_session"]]
    return {
        "smc_structure_bias": ready(bias, n),
        "smc_break_events": ready(breaks, n),
        "smc_equal_levels": ready(groups, n),
        "smc_sweep_events": ready(sweeps, n),
        "smc_latest_break": ready(breaks[-1], n)
        if breaks
        else missing(n, left + right + 1, "NO_STRUCTURE_BREAK", "UNDEFINED"),
        "smc_latest_sweep": ready(sweeps[-1], n)
        if sweeps
        else missing(n, left + right + 1, "NO_SWEEP", "UNDEFINED"),
    }
