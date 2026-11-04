"""Daily causal retest membership, independent for each EMA target."""

from typing import Any

from traderadar.strategies.config import LongCallConfig
from traderadar.strategies.contracts import StrategyInput
from traderadar.strategies.scoring import number, recent_cross, value


def evaluate_bounce(
    inputs: StrategyInput, period: int, config: LongCallConfig
) -> tuple[str, list[str], dict[str, bool | None], dict[str, Any]]:
    context = value(inputs, f"ema{period}_advance_episode")
    if (
        context is None
        and inputs.daily
        and f"ema{period}_advance_episode" in inputs.daily.values
        and inputs.daily.values[f"ema{period}_advance_episode"].status == "READY"
    ):
        return "NO_SETUP", ["NO_ACTIVE_ADVANCE_EPISODE"], {}, {}
    if not isinstance(context, dict):
        return "NOT_EVALUABLE", ["EPISODE_HISTORY_UNKNOWN"], {}, {}
    slope = number(inputs, f"ema{period}_slope5")
    distance = number(inputs, f"ema{period}_distance_pct")
    if slope is None or distance is None:
        return "NOT_EVALUABLE", ["TARGET_CONTEXT_UNAVAILABLE"], {}, context
    first = context.get("first_retest")
    window = context.get("in_reaction_window")
    if window is None:
        return "NOT_EVALUABLE", ["RETEST_WINDOW_UNKNOWN"], {}, context
    outer = config.ema50_outer_distance if period == 50 else config.long_ema_outer_distance
    preferred = (
        config.ema50_preferred_distance if period == 50 else config.long_ema_preferred_distance
    )
    if slope <= 0 or abs(distance) > outer or not window or (period == 50 and first is not True):
        return "NO_SETUP", ["RETEST_MEMBERSHIP_NOT_MET"], {}, context
    close, op, ema = (number(inputs, key) for key in ("close", "open", f"ema{period}"))
    k, previous = number(inputs, "stochrsi_k3"), number(inputs, "previous_stochrsi_k")
    rising = k > previous if k is not None and previous is not None else None
    cross = recent_cross(inputs, config)
    recovering = (
        True
        if rising is True or cross is True
        else False
        if rising is False and cross is False
        else None
    )
    conditions = {
        "bullish_body": close > op if close is not None and op is not None else None,
        "close_above_target": close >= ema if close is not None and ema is not None else None,
        "recovering_momentum": recovering,
        "preferred_distance": abs(distance) <= preferred,
    }
    return (
        ("TECHNICAL_CONFIRMATION" if all(v is True for v in conditions.values()) else "DEVELOPING"),
        [],
        conditions,
        context,
    )
