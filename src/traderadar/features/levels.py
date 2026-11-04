"""Causal completed-period levels, strict pivots and range location."""

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any, cast

from traderadar.market.calendar import MarketCalendar, NYSECalendar

from .contracts import FeatureBar, FeatureConfig, FeatureValue
from .inputs import prepare_inputs
from .trend import missing, ready


def range_anchors(prices: Sequence[FeatureBar], config: FeatureConfig) -> dict[str, dict[str, Any]]:
    """Track causal trailing extremes, resetting only on confirmed swing-leg changes.

    The caller supplies one contiguous valid price segment. A swing at i-N is
    confirmed against the following N bars, with high taking precedence over low.
    Initial leg 0 means the first qualifying high does not initialize an anchor.
    """
    anchors: dict[str, dict[str, Any]] = {}
    leg = 0
    length = config.range_swing_length
    for i, bar in enumerate(prices):
        for side, anchor in anchors.items():
            value = getattr(bar, side)
            if value >= anchor["price"] if side == "high" else value <= anchor["price"]:
                anchor.update(
                    price=value,
                    extreme_session=bar.session_date.isoformat(),
                    extreme_known_at=bar.session_date.isoformat(),
                )
        if i < length:
            continue
        origin = prices[i - length]
        following = prices[i - length + 1 : i + 1]
        next_leg = leg
        if cast(float, origin.high) > max(cast(float, b.high) for b in following):
            next_leg = 0
        elif cast(float, origin.low) < min(cast(float, b.low) for b in following):
            next_leg = 1
        if next_leg == leg:
            continue
        leg = next_leg
        side = "low" if leg == 1 else "high"
        anchors[side] = dict(
            source=f"range_swing_{side}",
            price=getattr(origin, side),
            original_price=getattr(origin, side),
            price_basis=config.adjustment_version,
            pivot_session=origin.session_date.isoformat(),
            confirmed_session=bar.session_date.isoformat(),
            known_at=bar.session_date.isoformat(),
            extreme_session=origin.session_date.isoformat(),
            extreme_known_at=bar.session_date.isoformat(),
            swing_length=length,
        )
    return anchors


def levels(
    prices: list[FeatureBar],
    daily: Sequence[FeatureBar],
    config: FeatureConfig,
    atr: float | None,
    calendar: MarketCalendar | None = None,
) -> dict[str, FeatureValue]:
    out: dict[str, FeatureValue] = {}
    if not prices:
        for key in (
            "pwh",
            "pwl",
            "pmh",
            "pml",
            "confirmed_high",
            "confirmed_low",
            "range_anchor_high",
            "range_anchor_low",
            "range_high",
            "range_low",
            "equilibrium",
            "range_position",
            "range_classification",
            "range_bands",
            "level_candidates",
            "nearest_support",
            "nearest_resistance",
            "at_levels",
        ):
            out[key] = missing(0, 1)
        return out
    calendar = calendar or NYSECalendar()
    current = prices[-1]
    count = len(prices)
    today = current.session_date
    candidates: list[dict[str, Any]] = []
    monday = today - timedelta(days=today.weekday())
    month = today.replace(day=1)
    previous_month_end = month - timedelta(days=1)
    periods = [
        ("pw", monday - timedelta(days=7), monday - timedelta(days=1)),
        ("pm", previous_month_end.replace(day=1), previous_month_end),
    ]
    by_date = {b.session_date: b for b in daily}
    for prefix, start, end in periods:
        expected = calendar.sessions(start, end)
        rows = [by_date[d] for d in expected if d in by_date]
        valid = len(rows) == len(expected) and bool(expected)
        if valid:
            valid = all(p.price_valid for p in prepare_inputs(rows, FeatureConfig(), calendar))
        for side in ("h", "l"):
            key = prefix + side
            if not valid:
                out[key] = missing(len(rows), len(expected), "INCOMPLETE_PERIOD", "MISSING_INPUT")
                continue
            extreme = (max if side == "h" else min)(
                cast(float, b.high if side == "h" else b.low) for b in rows
            )
            origin = next(
                b.session_date
                for b in reversed(rows)
                if (b.high if side == "h" else b.low) == extreme
            )
            known = calendar.sessions(end + timedelta(days=1), end + timedelta(days=10))[0]
            candidate: dict[str, Any] = dict(
                source_id=key,
                source=key,
                level_type="PRIOR_PERIOD_REFERENCE",
                price=extreme,
                original_price=extreme,
                price_basis=config.adjustment_version,
                pivot_session=origin.isoformat(),
                confirmed_session=known.isoformat(),
                known_at=known.isoformat(),
                period_start=start.isoformat(),
                period_end=end.isoformat(),
                age=sum(b.session_date > known for b in prices),
            )
            candidates.append(candidate)
            out[key] = ready(candidate, count)
    anchors: dict[str, dict[str, Any]] = {}
    left, right = config.pivot_left, config.pivot_right
    for i in range(left, count - right):
        b = prices[i]
        around = prices[i - left : i] + prices[i + 1 : i + right + 1]
        for side in ("high", "low"):
            value = getattr(b, side)
            valid_pivot = all(
                value > getattr(x, side) if side == "high" else value < getattr(x, side)
                for x in around
            )
            if not valid_pivot:
                continue
            confirmed = prices[i + right].session_date
            candidate = dict(
                source_id=f"pivot_{side}_{b.session_date}",
                source=f"pivot_{side}",
                level_type="PIVOT_REFERENCE",
                price=value,
                original_price=value,
                price_basis=config.adjustment_version,
                pivot_session=b.session_date.isoformat(),
                confirmed_session=confirmed.isoformat(),
                known_at=confirmed.isoformat(),
                age=count - 1 - (i + right),
            )
            anchors[side] = candidate
            if candidate["age"] < config.candidate_age:
                candidates.append(candidate)
    for side in ("high", "low"):
        out["confirmed_" + side] = (
            ready(anchors[side], count, left + right + 1)
            if side in anchors
            else missing(count, left + right + 1, "NO_CONFIRMED_PIVOT")
        )
    trailing = range_anchors(prices, config)
    for side in ("high", "low"):
        out["range_anchor_" + side] = (
            ready(trailing[side], count, config.range_swing_length + 1)
            if side in trailing
            else missing(count, config.range_swing_length + 1, "NO_CONFIRMED_RANGE_SWING")
        )
    high = trailing.get("high", {}).get("price")
    low = trailing.get("low", {}).get("price")
    if high is not None and low is not None and high > low:
        midpoint = (high + low) / 2
        close = current.close
        assert close is not None
        position = 100 * (close - low) / (high - low)
        classification = (
            "BELOW_RANGE"
            if position < 0
            else "ABOVE_RANGE"
            if position > 100
            else "DISCOUNT"
            if position < 50
            else "PREMIUM"
            if position > 50
            else "EQUILIBRIUM"
        )
        for key, value in [
            ("range_high", high),
            ("range_low", low),
            ("equilibrium", midpoint),
            ("range_position", position),
            ("range_classification", classification),
            (
                "range_bands",
                {
                    name: [low + (high - low) * p / 100 for p in band]
                    for name, band in [
                        ("discount", config.discount_band),
                        ("equilibrium", config.equilibrium_band),
                        ("premium", config.premium_band),
                    ]
                },
            ),
        ]:
            out[key] = ready(value, count, config.range_swing_length + 1)
    else:
        for key in (
            "range_high",
            "range_low",
            "equilibrium",
            "range_position",
            "range_classification",
            "range_bands",
        ):
            out[key] = missing(count, config.range_swing_length + 1, "NO_VALID_RANGE", "UNDEFINED")
    close = current.close
    assert close is not None
    for c in candidates:
        price = c["price"]
        c["distance_pct"] = 100 * (price - close) / close
        c["distance_atr"] = (price - close) / atr if atr else None
        c["absolute_distance"] = abs(price - close)
        touches: list[int] = []
        breaks: list[tuple[int, str]] = []
        known = date.fromisoformat(c["known_at"])
        for i, bar in enumerate(prices):
            assert bar.low is not None and bar.high is not None and bar.close is not None
            if bar.session_date < known:
                continue
            eligible_touch = bar.session_date > known if c["source"].startswith("pivot_") else True
            if config.timeframe == "1w" and bar.source_days:
                eligible_touch = any(
                    d.session_date >= known
                    and d.low is not None
                    and d.high is not None
                    and d.low <= price <= d.high
                    for d in bar.source_days
                )
                if c["source"].startswith("pivot_") and bar.session_date == known:
                    eligible_touch = False
            if eligible_touch and bar.low <= price <= bar.high:
                touches.append(i)
            if i and prices[i - 1].session_date >= known:
                previous = prices[i - 1].close
                assert previous is not None
                direction = (
                    "ABOVE"
                    if previous <= price < bar.close
                    else ("BELOW" if previous >= price > bar.close else None)
                )
                if direction:
                    breaks.append((i, direction))
        c["touch"] = bool(touches and touches[-1] == count - 1)
        c["last_touch_age"] = count - 1 - touches[-1] if touches else None
        c["last_touch_session"] = prices[touches[-1]].session_date.isoformat() if touches else None
        c["break"] = breaks[-1][1] if breaks and breaks[-1][0] == count - 1 else None
        c["last_break_age"] = count - 1 - breaks[-1][0] if breaks else None
        c["last_break_session"] = prices[breaks[-1][0]].session_date.isoformat() if breaks else None
    candidates.sort(
        key=lambda c: (
            c["absolute_distance"],
            -date.fromisoformat(c["confirmed_session"]).toordinal(),
            c["source_id"],
        )
    )
    out["level_candidates"] = ready(candidates, count)
    for key in ("nearest_support", "nearest_resistance"):
        nearest: dict[str, Any] | None = next(
            (
                c
                for c in candidates
                if (c["price"] < close if key == "nearest_support" else c["price"] > close)
            ),
            None,
        )
        out[key] = (
            ready(nearest, count) if nearest else missing(count, 1, "NO_CANDIDATE", "UNDEFINED")
        )
    out["at_levels"] = ready([c for c in candidates if c["price"] == close], count)
    return out
