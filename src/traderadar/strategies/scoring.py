"""Transparent bounded scores; unavailable evidence is never a zero vote."""

import math
from typing import Any

from traderadar.strategies.config import LongCallConfig
from traderadar.strategies.contracts import (
    CandidateAssessment,
    ScoreComponent,
    StrategyInput,
    TechnicalScore,
)


def value(inputs: StrategyInput, key: str) -> Any:
    if inputs.daily is None:
        return None
    item = inputs.daily.values.get(key)
    if item is None or item.status != "READY":
        return None
    v = item.value
    if isinstance(v, (int, float)) and not math.isfinite(v):
        return None
    return v


def number(inputs: StrategyInput, key: str) -> float | None:
    v = value(inputs, key)
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def clip(v: float) -> float:
    return max(0.0, min(1.0, v))


def recent_cross(
    inputs: StrategyInput,
    config: LongCallConfig,
    key: str = "stochrsi_kd_event",
    *,
    max_age: int | None = None,
) -> bool | None:
    event = value(inputs, key)
    if event is None:
        # READY null means a known no-event series, unlike an unsupported field.
        item = inputs.daily.values.get(key) if inputs.daily else None
        return False if item is not None and item.status == "READY" else None
    if not isinstance(event, dict):
        return None
    age = event.get("age_sessions")
    direction = event.get("direction")
    if (
        direction not in ("BULLISH", "BEARISH", "ABOVE", "BELOW")
        or not isinstance(age, (int, float))
        or isinstance(age, bool)
        or not math.isfinite(age)
        or age < 0
    ):
        return None
    return (
        event.get("direction") in ("BULLISH", "ABOVE")
        and isinstance(age, (int, float))
        and 0 <= age <= (config.cross_max_age if max_age is None else max_age)
    )


def technical_score(
    inputs: StrategyInput,
    period: int,
    preferred: float,
    config: LongCallConfig,
    *,
    breakout: bool = False,
    resistance: float | None = None,
) -> TechnicalScore:
    components: list[ScoreComponent] = []

    def add(
        name: str, maximum: float, observed: Any, fraction: float | None, keys: tuple[str, ...] = ()
    ) -> None:
        weights = config.breakout_weights if breakout else config.core_weights
        if name.startswith("smc_"):
            maximum *= weights.smc / 20
        elif name.startswith("freshness_"):
            maximum *= weights.freshness / 20
        elif name in (
            "target_proximity",
            "approach",
            "side_of_target",
            "breakout_location",
            "bullish_body",
            "top_quarter_close",
            "bb_lower_half",
            "bb_lower_band_rejection",
            "bb_follow_through",
        ):
            maximum *= weights.location / 15
        elif name == "target_slope5" or name.startswith("ema"):
            maximum *= weights.trend / 20
        elif name in ("daily_body_location", "rvol_participation", "above_mean_volume"):
            maximum *= weights.participation / 10
        else:
            maximum *= weights.momentum / 10
        warnings = []
        for key in keys:
            item = inputs.daily.values.get(key) if inputs.daily else None
            if item:
                warnings.extend(item.warnings)
                if item.mature is False:
                    warnings.append(f"{key}: SEED_SENSITIVE")
                elif key.startswith("ema") and item.mature is None:
                    warnings.append(f"{key}: MATURITY_UNKNOWN")
        components.append(
            ScoreComponent(
                name=name,
                maximum=maximum,
                value=observed,
                observations={k: value(inputs, k) for k in keys},
                earned_points=maximum * clip(fraction) if fraction is not None else None,
                available=fraction is not None,
                reasons=[] if fraction is not None else ["EVIDENCE_UNAVAILABLE"],
                warnings=list(dict.fromkeys(warnings)),
            )
        )

    def positive(name: str, maximum: float, key: str) -> None:
        v = number(inputs, key)
        add(name, maximum, v, float(v > 0) if v is not None else None, (key,))

    close, ema = number(inputs, "close"), number(inputs, f"ema{period}")
    distance = number(inputs, f"ema{period}_distance_pct")
    op, hi, lo = (number(inputs, k) for k in ("open", "high", "low"))
    k, d = number(inputs, "stochrsi_k3"), number(inputs, "stochrsi_d3")
    previous = number(inputs, "previous_stochrsi_k")
    rvol = number(inputs, "rvol20")
    if breakout:
        excess = (
            100 * (close / resistance - 1) - config.breakout_buffer_pct
            if close is not None and resistance is not None and resistance > 0
            else None
        )
        add("breakout_location", 9, excess, clip(1 - excess / 3) if excess is not None else None)
        add(
            "bullish_body",
            3,
            [op, close],
            float(close > op) if close is not None and op is not None else None,
        )
        add(
            "top_quarter_close",
            3,
            [lo, hi, close],
            float(close >= lo + 0.75 * (hi - lo))
            if close is not None and hi is not None and lo is not None and hi > lo
            else None,
        )
    else:
        add(
            "target_proximity",
            6,
            distance,
            clip(1 - abs(distance) / preferred) if distance is not None else None,
            (f"ema{period}_distance_pct",),
        )
        positive("approach", 2, f"ema{period}_approach_velocity")
        add(
            "side_of_target",
            2,
            [close, ema],
            float(close >= ema) if close is not None and ema is not None else None,
        )
        pullback = value(inputs, "bollinger_pullback")
        for name, maximum, key in (
            ("bb_lower_half", 1, "lower_half"),
            ("bb_lower_band_rejection", 2, "rejection"),
            ("bb_follow_through", 2, "follow_through"),
        ):
            observed = pullback.get(key) if isinstance(pullback, dict) else None
            add(
                name,
                maximum,
                observed,
                float(observed) if isinstance(observed, bool) else None,
                ("bollinger_pullback",),
            )
    positive("target_slope5", 8, f"ema{period}_slope5")
    slope_target = period if period in (100, 200) else 50
    positive(f"ema{slope_target}_slope10", 4, f"ema{slope_target}_slope10")
    others = [p for p in (50, 100, 200) if p != slope_target]
    for p in others:
        positive(f"ema{p}_slope10", 3, f"ema{p}_slope10")
    ordering = value(inputs, "ema_ordering")
    add(
        "ema_ordering",
        2,
        ordering,
        float(ordering == "BULLISH") if ordering is not None else None,
        ("ema_ordering",),
    )
    if breakout:
        add(
            "k_rising",
            2.5,
            [k, previous],
            float(k > previous) if k is not None and previous is not None else None,
        )
        add("k_above_d", 1.5, [k, d], float(k > d) if k is not None and d is not None else None)
        add("k_below80", 1, k, float(k < 80) if k is not None else None)
        add("rvol_participation", 6, rvol, clip(rvol - 1) if rvol is not None else None)
        volume, mean = number(inputs, "volume"), number(inputs, "rvol20_baseline")
        add(
            "above_mean_volume",
            4,
            [volume, mean],
            float(volume > mean) if volume is not None and mean is not None else None,
        )
    else:
        cross = recent_cross(inputs, config)
        event = value(inputs, "stochrsi_kd_event")
        fraction: float | None = None
        if cross is False:
            fraction = 0
        elif cross is True and isinstance(event, dict):
            ek, ed = event.get("k"), event.get("d")
            if isinstance(ek, (int, float)) and isinstance(ed, (int, float)):
                fraction = 1 if max(ek, ed) < 20 else 0.5
        add("recent_bullish_cross", 3, event, fraction, ("stochrsi_kd_event",))
        recovery = recent_cross(inputs, config, "stochrsi_k20_event")
        add(
            "k_recovery_above20",
            1,
            value(inputs, "stochrsi_k20_event"),
            float(recovery) if recovery is not None else None,
        )
        add(
            "current_kd_relationship",
            1,
            [k, d],
            float(k > d and k < 80) if k is not None and d is not None else None,
        )
        add(
            "daily_body_location",
            4,
            [op, hi, lo, close],
            float(close > op and close >= (hi + lo) / 2)
            if op is not None and hi is not None and lo is not None and close is not None
            else None,
        )
        add("rvol_participation", 6, rvol, clip(rvol - 0.5) if rvol is not None else None)
    for name, maximum, keys in (
        ("rsi14_rising", 1, ("rsi14", "rsi14_previous", "rsi14_previous2")),
        (
            "macd_histogram_improving",
            2,
            ("macd_histogram", "macd_histogram_previous", "macd_histogram_previous2"),
        ),
    ):
        current, prior, earlier = (number(inputs, key) for key in keys)
        add(
            name,
            maximum,
            [current, prior, earlier],
            float(current > prior > earlier)
            if current is not None and prior is not None and earlier is not None
            else None,
            keys,
        )
    rsi = number(inputs, "rsi14")
    add(
        "rsi14_healthy_range",
        1,
        rsi,
        float(40 <= rsi <= 65) if rsi is not None else None,
        ("rsi14",),
    )
    macd_cross = recent_cross(inputs, config, "macd_signal_cross_event", max_age=1)
    add(
        "recent_bullish_macd_cross",
        1,
        value(inputs, "macd_signal_cross_event"),
        float(macd_cross) if macd_cross is not None else None,
        ("macd_signal_cross_event",),
    )
    # One bucket per event family prevents correlated BOS/CHoCH double counting.
    for name, maximum, key in (
        ("smc_structural_break", 10, "smc_latest_break"),
        ("smc_sweep_reclaim", 8, "smc_latest_sweep"),
    ):
        event = value(inputs, key)
        feature = inputs.daily.values.get(key) if inputs.daily else None
        fraction = None
        if feature is not None and feature.status == "READY":
            fraction = 0.0
            if isinstance(event, dict):
                age = event.get("age")
                if isinstance(age, (int, float)) and age >= 0:
                    age_factor = 1.0 if age <= 2 else 0.5 if age <= 5 else 0.0
                    if event.get("invalidated") is None or event.get("direction") not in (
                        "BULLISH",
                        "BEARISH",
                    ):
                        fraction = None
                    elif event.get("direction") == "BULLISH" and event.get("invalidated") is False:
                        fraction = age_factor * (
                            0.5 if event.get("event_type") == "INITIAL_BREAK" else 1
                        )
                else:
                    fraction = None
        add(name, maximum, event, fraction, (key,))
    position = number(inputs, "smc_range_position")
    add(
        "smc_discount_position",
        2,
        position,
        float(position <= 0.5) if position is not None else None,
        ("smc_range_position",),
    )
    timing = value(inputs, "breakout20_entry_timing" if breakout else f"ema{period}_entry_timing")
    age = timing.get("confirmation_age") if isinstance(timing, dict) else None
    extension = timing.get("move_since_confirmation_atr") if isinstance(timing, dict) else None
    invalid = isinstance(timing, dict) and timing.get("stage") == "INVALIDATED"
    age_fraction = None
    if isinstance(age, (int, float)) and age >= 0:
        age_fraction = 1 if age <= 1 else 0.7 if age == 2 else 0.3 if age == 3 else 0
    extension_fraction = None
    if isinstance(extension, (int, float)) and math.isfinite(extension):
        extension_fraction = (
            1 if extension <= 0.25 else 0.7 if extension <= 0.5 else 0.3 if extension <= 1 else 0
        )
    add("freshness_first_confirmation_age", 10, age, 0 if invalid else age_fraction)
    add("freshness_extension", 10, extension, 0 if invalid else extension_fraction)
    available = sum(c.maximum for c in components if c.available)
    earned = sum(c.earned_points or 0 for c in components)
    return TechnicalScore(
        components=components,
        earned_points=earned,
        available_max=available,
        configured_max=config.configured_max,
        deferred_max=config.deferred_max,
        coverage=available / config.configured_max,
        technical_normalized=100 * earned / available if available else None,
    )


def ranking_score(score: TechnicalScore | None) -> float | None:
    """FRESHNESS_MULTIPLIER_V1: retain raw points; rank complete evidence only.

    With default weights, quality uses 60 points and freshness uses 20.
    Actual component maxima support configured category weights without giving
    missing evidence an artificially favorable denominator.
    """
    if score is None or not score.components:
        return None
    if any(not c.available or c.earned_points is None for c in score.components):
        return None
    fresh = [c for c in score.components if c.name.startswith("freshness_")]
    quality = [c for c in score.components if not c.name.startswith("freshness_")]
    fresh_max = sum(c.maximum for c in fresh)
    quality_max = sum(c.maximum for c in quality)
    if fresh_max <= 0 or quality_max <= 0:
        return None
    if not math.isclose(fresh_max + quality_max, score.configured_max):
        return None
    quality_fraction = sum(c.earned_points or 0 for c in quality) / quality_max
    fresh_fraction = sum(c.earned_points or 0 for c in fresh) / fresh_max
    return 100 * clip(quality_fraction) * (0.4 + 0.6 * clip(fresh_fraction))


def rank_key(item: CandidateAssessment) -> tuple[Any, ...]:
    score = item.score
    adjusted = ranking_score(score)
    return (
        {
            "EARLY_REVERSAL": 0,
            "AT_SUPPORT": 1,
            "APPROACHING": 1,
            "RECOVERED_EXTENDED": 3,
            "INVALIDATED": 4,
        }.get(item.phase or "UNKNOWN", 2),
        item.state != "TECHNICAL_CONFIRMATION",
        -(score.coverage if score else 0),
        adjusted is None,
        -adjusted if adjusted is not None else 0,
        -(score.technical_normalized or 0) if score else 0,
        -(score.earned_points if score else 0),
        item.symbol,
        item.setup.value,
        item.security_id,
    )


def ranked_groups(assessments: list[CandidateAssessment]) -> dict[str, list[CandidateAssessment]]:
    groups: dict[str, list[CandidateAssessment]] = {}
    for item in assessments:
        if item.state in ("DEVELOPING", "TECHNICAL_CONFIRMATION"):
            groups.setdefault(f"{item.profile.value}:{item.score_contract}", []).append(item)
    return {key: sorted(items, key=rank_key) for key, items in sorted(groups.items())}
