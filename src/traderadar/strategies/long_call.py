"""Offline six-family evaluation. No option entry readiness is inferred."""

import math
from datetime import datetime
from typing import Any

from traderadar.models.trade_thesis import TargetReference, ThesisDraft
from traderadar.setups.ema_bounce import evaluate_bounce
from traderadar.setups.volume_breakout import evaluate_breakout
from traderadar.strategies.config import LongCallConfig
from traderadar.strategies.contracts import (
    CandidateAssessment,
    Profile,
    ScanState,
    SetupType,
    StrategyInput,
)
from traderadar.strategies.scoring import number, recent_cross, technical_score, value


def _thesis(
    inputs: StrategyInput,
    result: CandidateAssessment,
    config: LongCallConfig,
    reference: dict[str, Any],
) -> ThesisDraft:
    spot = number(inputs, "close")
    candidates = []
    for key, kind in (
        ("prior_swing_high", "CONFIRMED_SWING_HIGH"),
        ("resistance_references", "KNOWN_RESISTANCE"),
        ("level_candidates", "KNOWN_RESISTANCE"),
        ("cached_history_high", "CACHED_HISTORY_HIGH"),
    ):
        raw = value(inputs, key)
        for item in raw if isinstance(raw, list) else [raw]:
            if not isinstance(item, dict):
                continue
            if key == "level_candidates" and item.get("source") not in ("pwh", "pmh", "pivot_high"):
                continue
            try:
                target = TargetReference(
                    price=float(item["price"]),
                    kind=kind,
                    source_id=str(item["source_id"]),
                    known_at=item["known_at"],
                    price_basis=item["price_basis"],
                    inputs=item,
                )
            except (ValueError, KeyError, TypeError):
                continue
            known = (
                target.known_at.date() if isinstance(target.known_at, datetime) else target.known_at
            )
            if (
                spot is not None
                and target.price > spot
                and known <= inputs.signal_session
                and target.price_basis == config.supported_price_basis
            ):
                candidates.append(target)
    if config.round_number_step and spot:
        price = (math.floor(spot / config.round_number_step) + 1) * config.round_number_step
        candidates.append(
            TargetReference(
                price=price,
                kind="ROUND_NUMBER_HEURISTIC",
                source_id="CONFIGURED_ROUND_STEP",
                known_at=inputs.signal_session,
                price_basis=config.supported_price_basis,
                inputs={"step": config.round_number_step},
            )
        )
    priority = {
        "CONFIRMED_SWING_HIGH": 0,
        "KNOWN_RESISTANCE": 1,
        "CACHED_HISTORY_HIGH": 2,
        "ROUND_NUMBER_HEURISTIC": 3,
    }
    candidates.sort(key=lambda t: (priority[t.kind], t.price, t.source_id))
    invalidation = reference.get("price")
    missing = []
    if not candidates:
        missing.append("DEFENSIBLE_TARGET_UNAVAILABLE")
    if spot is None:
        missing.append("SIGNAL_SPOT_UNAVAILABLE")
    if (
        invalidation is None
        or spot is None
        or not math.isfinite(invalidation)
        or invalidation <= 0
        or invalidation >= spot
    ):
        missing.append("VALID_INVALIDATION_UNAVAILABLE")
    if config.target_date is None or config.target_date <= inputs.signal_session:
        missing.append("EXPLICIT_FUTURE_TARGET_DATE_UNAVAILABLE")
    if config.invalidation_horizon_days is None:
        missing.append("EXPLICIT_INVALIDATION_HORIZON_UNAVAILABLE")
    return ThesisDraft(
        security_id=inputs.security_id,
        profile=result.profile.value,
        setup=result.setup.value,
        signal_spot=spot,
        technical_entry_trigger=result.confirmation,
        target_candidates=candidates,
        selected_target=candidates[0] if candidates else None,
        invalidation_price=invalidation,
        invalidation_reference=reference,
        target_date=config.target_date,
        invalidation_horizon_days=config.invalidation_horizon_days,
        status="INCOMPLETE" if missing else "SCENARIO_READY",
        missing_inputs=missing,
    )


def evaluate_long_call(inputs: StrategyInput, config: LongCallConfig) -> list[CandidateAssessment]:
    results = []
    for setup in config.enabled_setups:
        core = setup.value.startswith("CORE_")
        breakout = setup == SetupType.TACTICAL_VOLUME_BREAKOUT
        period = (
            20
            if setup == SetupType.CORE_EMA20_PULLBACK or breakout
            else 100
            if setup == SetupType.TACTICAL_EMA100_BOUNCE
            else 200
            if setup == SetupType.TACTICAL_EMA200_BOUNCE
            else 50
        )
        contract = (
            "CORE_PULLBACK_TIMING_V3"
            if core
            else "TACTICAL_BREAKOUT_TIMING_V3"
            if breakout
            else "TACTICAL_FIRST_BOUNCE_TIMING_V3"
            if period == 50
            else f"TACTICAL_EMA{period}_BOUNCE_TIMING_V3"
        )
        result = CandidateAssessment(
            security_id=inputs.security_id,
            symbol=inputs.symbol,
            profile=Profile.CORE if core else Profile.TACTICAL,
            setup=setup,
            state=ScanState.NOT_EVALUABLE,
            score_contract=contract,
            signal_session=inputs.signal_session,
            target_period=None if breakout else period,
            reasons=list(inputs.reasons),
            warnings=list(inputs.warnings),
            reconstructed=bool(
                (inputs.daily and inputs.daily.reconstructed)
                or (inputs.weekly and inputs.weekly.reconstructed)
            ),
        )
        results.append(result)
        drawdown = inputs.eligibility_evidence.get("drawdown_52w")
        if isinstance(drawdown, dict):
            result.evidence["drawdown_52w"] = drawdown
        if not inputs.eligibility_pass:
            result.reasons.append("BASIC_ELIGIBILITY_NOT_PASS")
            continue
        if not isinstance(drawdown, dict) or drawdown.get("status") not in (
            "PASS",
            "FAIL",
            "UNKNOWN",
        ):
            result.reasons.append("DRAWDOWN_52W_ELIGIBILITY_UNAVAILABLE")
            continue
        if drawdown["status"] != "PASS":
            gate_reasons = drawdown.get("reasons")
            if isinstance(gate_reasons, list):
                result.reasons.extend(r for r in gate_reasons if isinstance(r, str))
            result.reasons.append(
                "DRAWDOWN_52W_LIMIT_REACHED"
                if drawdown["status"] == "FAIL"
                else "DRAWDOWN_52W_ELIGIBILITY_UNKNOWN"
            )
            result.reasons = list(dict.fromkeys(result.reasons))
            if drawdown["status"] == "FAIL":
                result.state = ScanState.NO_SETUP
            continue
        if inputs.reasons or inputs.daily is None:
            if inputs.daily is None:
                result.reasons.append("DAILY_FEATURES_UNAVAILABLE")
            continue
        if (
            inputs.daily.session_date != inputs.signal_session
            or inputs.daily.adjustment_version != config.supported_price_basis
        ):
            result.reasons.append("DAILY_FEATURE_DEPENDENCY_MISMATCH")
            continue
        required = (
            ("close", "high", "low", "atr14")
            if breakout
            else (
                "close",
                "high",
                "low",
                "atr14",
                f"ema{period}",
                f"ema{period}_distance_pct",
                f"ema{period}_slope5",
            )
            + ((f"ema{period}_approach_velocity",) if core else ())
        )
        absent = [key for key in required if number(inputs, key) is None]
        if absent:
            result.reasons.extend(f"REQUIRED_FEATURE_UNAVAILABLE:{key}" for key in absent)
            continue
        for key in required:
            feature = inputs.daily.values[key]
            result.warnings.extend(feature.warnings)
            if key.startswith("ema") and feature.mature is False:
                result.warnings.append(f"{key}: SEED_SENSITIVE")
            elif key.startswith("ema") and feature.mature is None:
                result.warnings.append(f"{key}: MATURITY_UNKNOWN")
        close = number(inputs, "close")
        atr = number(inputs, "atr14")
        ema = number(inputs, f"ema{period}")
        distance = number(inputs, f"ema{period}_distance_pct")
        assert close is not None and atr is not None
        if close <= 0 or atr < 0 or (not breakout and (ema is None or ema <= 0)):
            result.reasons.append("INVALID_REQUIRED_FEATURE")
            continue
        result.target_ema = None if breakout else ema
        result.distance_pct = None if breakout else distance
        preferred = (
            config.ema20_preferred_distance
            if period == 20
            else config.ema50_preferred_distance
            if period == 50
            else config.long_ema_preferred_distance
        )
        reference: dict[str, Any] = {}
        if core:
            prior = [b for b in inputs.bars if b.session_date < inputs.signal_session][
                -config.pullback_lookback :
            ]
            if len(prior) != config.pullback_lookback or any(
                b.close is None or not math.isfinite(b.close) or b.close <= 0 for b in prior
            ):
                result.reasons.append("PULLBACK_CONTEXT_INCOMPLETE")
                continue
            assert ema is not None and distance is not None
            maximum = max(float(b.close) for b in prior if b.close is not None)
            result.evidence.update(
                {
                    "previous_max_close": maximum,
                    "pullback_atr_fraction": config.pullback_atr_fraction,
                    "current_reference_ema": ema,
                    "prior_sessions": [b.session_date.isoformat() for b in prior],
                }
            )
            outer = config.ema20_outer_distance if period == 20 else config.ema50_outer_distance
            timing = value(inputs, f"ema{period}_entry_timing")
            episode_member = isinstance(timing, dict) and timing.get("touch_session") is not None
            if atr == 0 or (
                not episode_member
                and (maximum - close < config.pullback_atr_fraction * atr or maximum <= ema)
            ):
                result.state = ScanState.NO_SETUP
                result.reasons.append("NO_MEANINGFUL_PULLBACK")
                continue
            if abs(distance) > outer:
                result.state = ScanState.NO_SETUP
                result.reasons.append("OUTSIDE_OUTER_BAND")
                continue
            slope = number(inputs, f"ema{period}_slope5")
            k = number(inputs, "stochrsi_k3")
            d = number(inputs, "stochrsi_d3")
            result.confirmation = {
                "preferred_distance": abs(distance) <= preferred,
                "rising_target": slope is not None and slope > 0,
                "recent_bullish_cross": recent_cross(inputs, config),
                "current_kd_relationship": k > d and k < 80
                if k is not None and d is not None
                else None,
                "close_above_target": close >= ema,
            }
            result.state = (
                ScanState.TECHNICAL_CONFIRMATION
                if all(v is True for v in result.confirmation.values())
                else ScanState.DEVELOPING
            )
            lows = [b.low for b in prior] + [number(inputs, "low")]
            if all(v is not None and math.isfinite(v) and v > 0 for v in lows):
                reference = {
                    "kind": "PULLBACK_LOW_MINUS_ATR",
                    "price": min(float(v) for v in lows if v is not None)
                    - config.invalidation_atr_buffer * atr,
                    "lows": lows,
                    "sessions": result.evidence["prior_sessions"]
                    + [inputs.signal_session.isoformat()],
                    "atr14": atr,
                    "buffer": config.invalidation_atr_buffer,
                    "price_basis": config.supported_price_basis,
                }
            else:
                reference = {"reason": "INVALIDATION_CONTEXT_INCOMPLETE"}
        else:
            state, reasons, confirmation, evidence = (
                evaluate_breakout(inputs, config)
                if breakout
                else evaluate_bounce(inputs, period, config)
            )
            result.state = ScanState(state)
            result.reasons.extend(reasons)
            result.confirmation = confirmation
            result.evidence.update(evidence)
            base = evidence.get("resistance") if breakout else evidence.get("cluster_low")
            if isinstance(base, (int, float)) and math.isfinite(base):
                reference = {
                    "kind": "BREAKOUT_RESISTANCE_MINUS_ATR"
                    if breakout
                    else "RETEST_CLUSTER_LOW_MINUS_ATR",
                    "price": base - config.invalidation_atr_buffer * atr,
                    "reference_price": base,
                    "atr14": atr,
                    "buffer": config.invalidation_atr_buffer,
                    "context": evidence,
                    "price_basis": config.supported_price_basis,
                    "condition": "CLOSE_BELOW_REFERENCE",
                }
            else:
                reference = {"reason": "INVALIDATION_CONTEXT_INCOMPLETE"}
        timing = value(
            inputs, "breakout20_entry_timing" if breakout else f"ema{period}_entry_timing"
        )
        result.evidence["entry_timing"] = timing
        bias = value(inputs, "smc_structure_bias")
        result.confirmation["bullish_smc"] = (
            None if bias in (None, "UNKNOWN") else bias == "BULLISH"
        )
        if isinstance(timing, dict):
            result.phase = timing.get("stage")
            if result.phase in ("RECOVERED", "EXTENDED"):
                result.phase = "RECOVERED_EXTENDED"
            age = timing.get("confirmation_age")
            extension = timing.get("move_since_confirmation_atr")
            fresh = (
                isinstance(age, (int, float))
                and 0 <= age <= config.freshness_max_age
                and isinstance(extension, (int, float))
                and math.isfinite(extension)
                and extension <= config.freshness_max_extension_atr
            )
            # Stored stage uses feature defaults; strategy thresholds control ranking.
            if result.phase in ("EARLY_REVERSAL", "RECOVERED_EXTENDED"):
                result.phase = "EARLY_REVERSAL" if fresh else "RECOVERED_EXTENDED"
            if result.phase == "INVALIDATED":
                result.state = ScanState.NO_SETUP
                result.reasons.append("ENTRY_TIMING_INVALIDATED")
            elif result.phase == "RECOVERED_EXTENDED":
                if result.state == ScanState.TECHNICAL_CONFIRMATION:
                    result.state = ScanState.DEVELOPING
                result.warnings.append("RECOVERED_EXTENDED_WATCH_ONLY")
            elif result.state == ScanState.TECHNICAL_CONFIRMATION and not fresh:
                result.state = ScanState.DEVELOPING
                result.warnings.append("ENTRY_FRESHNESS_NOT_CONFIRMED")
            for key in ("target_price", "reward_risk", "headroom_atr"):
                if timing.get(key) is None:
                    result.warnings.append(f"ENTRY_{key.upper()}_UNKNOWN")
            if timing.get("invalidation_price") is not None:
                reference = {
                    "kind": "CAUSAL_ENTRY_TIMING_INVALIDATION",
                    "price": timing["invalidation_price"],
                    "price_basis": config.supported_price_basis,
                    "timing": timing,
                }
        else:
            result.warnings.append("ENTRY_TIMING_UNKNOWN")
            if result.state == ScanState.TECHNICAL_CONFIRMATION:
                result.state = ScanState.DEVELOPING
        if result.state in (ScanState.DEVELOPING, ScanState.TECHNICAL_CONFIRMATION):
            result.score = technical_score(
                inputs,
                period,
                preferred,
                config,
                breakout=breakout,
                resistance=result.evidence.get("resistance") if breakout else None,
            )
            result.warnings.extend(w for c in result.score.components for w in c.warnings)
            target_slope = number(inputs, f"ema{period}_slope5")
            if not breakout and target_slope is not None and target_slope <= 0:
                result.warnings.append("NON_RISING_TARGET")
            event = value(inputs, "stochrsi_kd_event")
            if isinstance(event, dict) and event.get("direction") in ("BEARISH", "BELOW"):
                result.warnings.append("LATEST_CROSS_BEARISH")
            current_k = number(inputs, "stochrsi_k3")
            if current_k is not None and current_k >= 80:
                result.warnings.append("STOCHRSI_OVERBOUGHT")
            result.warnings = list(dict.fromkeys(result.warnings))
            result.thesis = _thesis(inputs, result, config, reference)
    return results
