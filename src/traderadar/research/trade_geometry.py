"""Causal frozen episode geometry, separate from strategy points and gates."""

from collections.abc import Sequence
from datetime import date, datetime
from math import exp, isfinite
from typing import Any, Literal

from traderadar.features.contracts import FeatureBar
from traderadar.market.calendar import MarketCalendar, NYSECalendar

from .common import atrs, prefix, validate
from .contracts import (
    Metric,
    Reference,
    ShadowConfig,
    TradeGeometrySnapshot,
    fingerprint,
    ready,
    unknown,
)


def compute_trade_geometry(
    bars: Sequence[FeatureBar],
    assessment: dict[str, Any],
    *,
    run_id: str,
    observation_id: int | str,
    security_id: int,
    decision_session: date,
    setup: str,
    historical_target: Reference | None = None,
    invalidation: Reference | None = None,
    resistance_candidates: Sequence[Reference] = (),
    resistance_history_complete: bool = False,
    config: ShadowConfig | None = None,
    calendar: MarketCalendar | None = None,
    cutoff: datetime | None = None,
    reconstructed: bool = True,
) -> TradeGeometrySnapshot:
    """Assessment is the frozen episode timing payload, never a mutable latest feature."""
    config, calendar = config or ShadowConfig(), calendar or NYSECalendar()
    bars = prefix(bars, decision_session, cutoff=cutoff, reconstructed=reconstructed)
    issue = validate(bars, decision_session, calendar=calendar)
    basis = bars[-1].price_basis if bars else "UNKNOWN"
    reasons = [issue] if issue else []
    names = (
        "decision_close",
        "atr14",
        "touch_age_sessions",
        "confirmation_age_sessions",
        "confirmation_price",
        "move_since_confirmation",
        "move_since_confirmation_atr",
        "ema_extension_atr",
        "rebound_from_low_atr",
        "invalidation_price",
        "risk_atr",
        "first_resistance_atr",
        "reward_risk_to_first_resistance",
        "original_opportunity_atr",
        "opportunity_remaining_fraction",
        "continuous_age_fraction",
    )
    metrics: dict[str, Metric] = {n: unknown(issue or "EPISODE_INPUT_UNAVAILABLE") for n in names}

    def day(key: str) -> date | None:
        value = assessment.get(key)
        return date.fromisoformat(value) if isinstance(value, str) else value

    touch, confirmation = day("touch_session"), day("confirmation_session")
    dates = [b.session_date for b in bars]
    close = bars[-1].close if bars and not issue else None
    series = atrs(bars) if not issue else []
    atr = series[-1] if series else None
    if close is not None:
        metrics["decision_close"] = ready(close)
    metrics["atr14"] = ready(atr) if atr and atr > 0 else unknown("ATR_UNAVAILABLE")
    for key, event in (("touch", touch), ("confirmation", confirmation)):
        if event is not None and event in dates and not issue:
            age = len(dates) - 1 - dates.index(event)
            metrics[f"{key}_age_sessions"] = ready(age)
            if key == "confirmation":
                metrics["continuous_age_fraction"] = ready(exp(-age / config.age_tau))
        elif event is not None:
            reasons.append(f"{key.upper()}_CLOCK_UNAVAILABLE")
    confirmed_price = assessment.get("confirmation_price")
    if confirmed_price is not None and isfinite(confirmed_price) and confirmed_price > 0:
        if confirmation is not None and confirmation in dates and not issue:
            metrics["confirmation_price"] = ready(confirmed_price)
            if close is not None:
                metrics["move_since_confirmation"] = ready(close - confirmed_price)
                if atr and atr > 0:
                    metrics["move_since_confirmation_atr"] = ready((close - confirmed_price) / atr)
    if atr and atr > 0 and close is not None:
        low = assessment.get("pullback_low")
        if low is not None and isfinite(low):
            metrics["rebound_from_low_atr"] = ready((close - low) / atr)
        # Explicit selected EMA; breakouts never inherit an EMA extension.
        ema = assessment.get("selected_ema")
        if "BREAKOUT" not in setup and ema is not None and isfinite(ema):
            metrics["ema_extension_atr"] = ready((close - ema) / atr)
        elif "BREAKOUT" in setup:
            metrics["ema_extension_atr"] = unknown("NOT_APPLICABLE_BREAKOUT", "UNDEFINED")

    def active(ref: Reference) -> bool:
        return (
            ref.known_at <= decision_session
            and ref.price_basis == basis
            and (ref.active_since is None or ref.active_since <= decision_session)
            and (ref.invalidated_at is None or ref.invalidated_at > decision_session)
            and (ref.retired_at is None or ref.retired_at > decision_session)
        )

    if invalidation and (
        invalidation.known_at > decision_session or invalidation.price_basis != basis
    ):
        reasons.append("INVALIDATION_NOT_CAUSAL_OR_BASIS_MISMATCH")
        invalidation = None
    risk = close - invalidation.price if close is not None and invalidation else None
    if invalidation:
        metrics["invalidation_price"] = ready(invalidation.price)
    if risk is not None and risk <= 0:
        metrics["risk_atr"] = unknown("INVALID_RISK", "INVALID_INPUT")
        reasons.append("INVALID_RISK")
    elif risk is not None and atr and atr > 0:
        metrics["risk_atr"] = ready(risk / atr)
    if historical_target and (
        confirmation is None
        or historical_target.known_at >= confirmation
        or historical_target.price_basis != basis
    ):
        reasons.append("HISTORICAL_TARGET_NOT_ELIGIBLE_AT_CONFIRMATION")
        historical_target = None
    state: Literal["AHEAD", "TOUCHED", "EXHAUSTED", "UNKNOWN"] = "UNKNOWN"
    if historical_target and close is not None and confirmation in dates:
        seen = [b for b in bars if b.session_date >= confirmation]
        state = (
            "EXHAUSTED"
            if any(b.close is not None and b.close > historical_target.price for b in seen)
            else "TOUCHED"
            if any(b.high is not None and b.high >= historical_target.price for b in seen)
            else "AHEAD"
        )
        if confirmed_price and confirmed_price > 0:
            original = historical_target.price - confirmed_price
            catr = series[dates.index(confirmation)] if series else None
            if original > 0:
                metrics["opportunity_remaining_fraction"] = ready(
                    (historical_target.price - close) / original
                )
                if catr and catr > 0:
                    metrics["original_opportunity_atr"] = ready(original / catr)
            else:
                metrics["original_opportunity_atr"] = unknown(
                    "NONPOSITIVE_ORIGINAL_OPPORTUNITY", "INVALID_INPUT"
                )
    eligible = []
    for ref in resistance_candidates:
        age = len(calendar.sessions(ref.known_at, decision_session)) - 1
        if (
            close is not None
            and ref.price > close
            and active(ref)
            and ref.source_type in ("pwh", "pmh", "pivot_high")
            and 0 <= age <= config.target_max_known_age_sessions
        ):
            eligible.append(ref)
    first = min(eligible, key=lambda r: (r.price, r.known_at, r.source_id), default=None)
    if first and close is not None:
        reward = first.price - close
        if atr and atr > 0:
            metrics["first_resistance_atr"] = ready(reward / atr)
        if risk is not None and risk > 0:
            metrics["reward_risk_to_first_resistance"] = ready(reward / risk)
    else:
        reason = (
            "NO_KNOWN_RESISTANCE"
            if resistance_history_complete
            else "RESISTANCE_HISTORY_UNAVAILABLE"
        )
        metrics["first_resistance_atr"] = unknown(
            reason, "UNDEFINED" if resistance_history_complete else "MISSING_INPUT"
        )
        metrics["reward_risk_to_first_resistance"] = metrics["first_resistance_atr"]
    target_state = (
        "INVALID_RISK"
        if risk is not None and risk <= 0
        else "ATR_UNAVAILABLE"
        if not atr
        else "NO_KNOWN_TARGET"
        if historical_target is None
        else "TARGET_EXHAUSTED"
        if state == "EXHAUSTED"
        else state
    )
    extension = metrics[
        "move_since_confirmation_atr" if "BREAKOUT" in setup else "ema_extension_atr"
    ].value
    headroom = metrics["first_resistance_atr"].value
    rr = metrics["reward_risk_to_first_resistance"].value
    budget = 1.5 if "BREAKOUT" in setup else 1.0
    rebound = metrics["rebound_from_low_atr"].value
    diagnostics = {
        "age_arm": "TIMING_CONTINUOUS_AGE_V1",
        "extension_budget_atr": budget,
        "extension_exceeded": extension > budget if extension is not None else None,
        "headroom_below_budget": headroom < budget if headroom is not None else None,
        "reward_risk_below_1_5": rr < 1.5 if rr is not None else None,
        "rebound_bin": None
        if rebound is None
        else "<0.5"
        if rebound < 0.5
        else "0.5–1"
        if rebound < 1
        else "1–2"
        if rebound < 2
        else ">=2",
        "baseline_score_effect": 0,
    }
    return TradeGeometrySnapshot(
        run_id=run_id,
        observation_id=observation_id,
        security_id=security_id,
        decision_session=decision_session,
        setup=setup,
        price_basis=basis,
        input_fingerprint=fingerprint(
            [
                bars,
                assessment,
                historical_target,
                invalidation,
                eligible,
                resistance_history_complete,
            ]
        ),
        configuration_fingerprint=fingerprint(config),
        availability_cutoff=cutoff,
        reconstructed=reconstructed,
        input_observed_at=max((b.fetched_at for b in bars if b.fetched_at), default=None),
        reasons=tuple(reasons),
        touch_session=touch,
        confirmation_session=confirmation,
        invalidation=invalidation,
        historical_target=historical_target,
        historical_target_status=state,
        first_resistance=first,
        target_state=target_state,
        metrics=metrics,
        diagnostics=diagnostics,
    )
