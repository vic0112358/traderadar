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
    inputs: StrategyInput, config: LongCallConfig, key: str = "stochrsi_kd_event"
) -> bool | None:
    event = value(inputs, key)
    if event is None:
        # READY null means a known no-event series, unlike an unsupported field.
        item = inputs.daily.values.get(key) if inputs.daily else None
        return False if item is not None and item.status == "READY" else None
    if not isinstance(event, dict):
        return None
    age = event.get("age_sessions")
    return (
        event.get("direction") in ("BULLISH", "ABOVE")
        and isinstance(age, (int, float))
        and 0 <= age <= config.cross_max_age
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
        if name in (
            "target_proximity",
            "approach",
            "side_of_target",
            "breakout_location",
            "bullish_body",
            "top_quarter_close",
        ):
            maximum *= weights.location / 25
        elif name == "target_slope5" or name.startswith("ema"):
            maximum *= weights.trend / 20
        elif name in ("daily_body_location", "rvol_participation", "above_mean_volume"):
            maximum *= weights.participation / 10
        else:
            maximum *= weights.momentum / 20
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
        add("breakout_location", 15, excess, clip(1 - excess / 3) if excess is not None else None)
        add(
            "bullish_body",
            5,
            [op, close],
            float(close > op) if close is not None and op is not None else None,
        )
        add(
            "top_quarter_close",
            5,
            [lo, hi, close],
            float(close >= lo + 0.75 * (hi - lo))
            if close is not None and hi is not None and lo is not None and hi > lo
            else None,
        )
    else:
        add(
            "target_proximity",
            15,
            distance,
            clip(1 - abs(distance) / preferred) if distance is not None else None,
            (f"ema{period}_distance_pct",),
        )
        positive("approach", 5, f"ema{period}_approach_velocity")
        add(
            "side_of_target",
            5,
            [close, ema],
            float(close >= ema) if close is not None and ema is not None else None,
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
            10,
            [k, previous],
            float(k > previous) if k is not None and previous is not None else None,
        )
        add("k_above_d", 6, [k, d], float(k > d) if k is not None and d is not None else None)
        add("k_below80", 4, k, float(k < 80) if k is not None else None)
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
        add("recent_bullish_cross", 10, event, fraction, ("stochrsi_kd_event",))
        recovery = recent_cross(inputs, config, "stochrsi_k20_event")
        add(
            "k_recovery_above20",
            6,
            value(inputs, "stochrsi_k20_event"),
            float(recovery) if recovery is not None else None,
        )
        add(
            "current_kd_relationship",
            4,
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
    available = sum(c.maximum for c in components if c.available)
    earned = sum(c.earned_points or 0 for c in components)
    return TechnicalScore(
        components=components,
        earned_points=earned,
        available_max=available,
        coverage=available / 75,
        technical_normalized=100 * earned / available if available else None,
    )


def rank_key(item: CandidateAssessment) -> tuple[Any, ...]:
    score = item.score
    return (
        item.state != "TECHNICAL_CONFIRMATION",
        -(score.coverage if score else 0),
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
