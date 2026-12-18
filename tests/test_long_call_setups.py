from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from traderadar.features.contracts import FeatureBar, FeatureSnapshot, FeatureValue
from traderadar.strategies.config import LongCallConfig
from traderadar.strategies.contracts import ScanState, SetupType, StrategyInput
from traderadar.strategies.long_call import evaluate_long_call
from traderadar.strategies.scoring import ranked_groups, technical_score


def fixture(**changes):
    session = date(2026, 10, 13)
    values = dict(
        close=100,
        open=98,
        high=101,
        low=97,
        atr14=2,
        volume=200,
        volume_avg20=100,
        rvol20_baseline=100,
        rvol20=2,
        stochrsi_k3=30,
        stochrsi_d3=25,
        bollinger_pullback={"lower_half": True, "rejection": True, "follow_through": True},
        previous_stochrsi_k=20,
        rsi14=55,
        rsi14_previous=54,
        rsi14_previous2=53,
        macd_histogram=-0.1,
        macd_histogram_previous=-0.2,
        macd_histogram_previous2=-0.3,
        macd_signal_cross_event={"direction": "BULLISH", "age_sessions": 0},
        ema_ordering="BULLISH",
        smc_structure_bias="BULLISH",
        smc_range_position=0.25,
        smc_latest_break={
            "direction": "BULLISH",
            "age": 0,
            "event_type": "BOS",
            "invalidated": False,
        },
        smc_latest_sweep={
            "direction": "BULLISH",
            "age": 0,
            "event_type": "SWEEP_RECLAIM",
            "invalidated": False,
        },
        breakout20_entry_timing={
            "stage": "EARLY_REVERSAL",
            "confirmation_age": 0,
            "move_since_confirmation_atr": 0,
        },
        stochrsi_kd_event={"direction": "ABOVE", "age_sessions": 5, "k": 10, "d": 9},
        stochrsi_k20_event={"direction": "ABOVE", "age_sessions": 5},
        prior_swing_high={
            "price": 110,
            "source_id": "pivot1",
            "known_at": "2026-10-12",
            "price_basis": "PROVIDER_SPLIT_ONLY_V1",
        },
    )
    for n in (20, 50, 100, 200):
        values.update(
            {
                f"ema{n}_entry_timing": {
                    "stage": "EARLY_REVERSAL",
                    "confirmation_age": 0,
                    "move_since_confirmation_atr": 0,
                },
                f"ema{n}": 100,
                f"ema{n}_distance_pct": 0,
                f"ema{n}_slope5": 1,
                f"ema{n}_slope10": 1,
                f"ema{n}_approach_velocity": 1,
                f"ema{n}_advance_episode": {
                    "first_retest": True,
                    "in_reaction_window": True,
                    "cluster_number": 1,
                    "cluster_low": 97,
                },
            }
        )
    values.update(changes)
    snapshot = FeatureSnapshot(
        provider="test",
        timeframe="1d",
        session_date=session,
        calculation_version="TECHNICAL_V1.2.0",
        adjustment_version="PROVIDER_SPLIT_ONLY_V1",
        configuration_fingerprint="a",
        input_fingerprint="b",
        source_segment_start=session,
        values={k: FeatureValue(value=v, status="READY", mature=True) for k, v in values.items()},
    )
    bars = [
        FeatureBar(
            session_date=session - timedelta(days=i),
            open=101,
            high=102,
            low=98,
            close=102,
            volume=100,
        )
        for i in range(20, 0, -1)
    ]
    return StrategyInput(
        security_id=1,
        symbol="ABC",
        signal_session=session,
        daily=snapshot,
        bars=bars,
        eligibility_evidence={"drawdown_52w": {"status": "PASS"}},
    )


def test_six_families_and_honest_score():
    results = evaluate_long_call(fixture(), LongCallConfig())
    assert len(results) == 6
    assert results[0].state == ScanState.TECHNICAL_CONFIRMATION
    assert results[0].score.earned_points == 80
    assert results[0].score.available_max == 80
    assert results[0].thesis.selected_target.source_id == "pivot1"
    assert results[0].thesis.status == "INCOMPLETE"
    assert results[2].state == ScanState.NO_SETUP
    assert all(r.state == ScanState.TECHNICAL_CONFIRMATION for r in results[3:])
    assert len(ranked_groups(results)) == 4


@pytest.mark.parametrize(
    "distance,state",
    [
        (3, "TECHNICAL_CONFIRMATION"),
        (-3, "TECHNICAL_CONFIRMATION"),
        (6, "DEVELOPING"),
        (-6, "DEVELOPING"),
        (6.001, "NO_SETUP"),
    ],
)
def test_core_outer_inclusive(distance, state):
    results = evaluate_long_call(fixture(ema20_distance_pct=distance), LongCallConfig())
    assert results[0].state == state


def test_half_atr_zero_and_negative_slope():
    x = fixture(close=101, ema20=100)
    assert evaluate_long_call(x, LongCallConfig())[0].state == "TECHNICAL_CONFIRMATION"
    assert evaluate_long_call(fixture(atr14=0), LongCallConfig())[0].state == "NO_SETUP"
    assert evaluate_long_call(fixture(ema20_slope5=-1), LongCallConfig())[0].state == "DEVELOPING"


def test_missing_optional_is_null_and_coverage_first():
    x = fixture()
    del x.daily.values["ema200_slope10"]
    a = evaluate_long_call(x, LongCallConfig())[0]
    assert a.score.available_max == 78.5
    c = next(c for c in a.score.components if c.name == "ema200_slope10")
    assert c.earned_points is None and not c.available
    assert a.score.deferred_max == 20
    assert evaluate_long_call(x, LongCallConfig())[-1].state == "TECHNICAL_CONFIRMATION"
    del x.daily.values["ema200"]
    assert evaluate_long_call(x, LongCallConfig())[-1].state == "NOT_EVALUABLE"


def test_event_time_location_and_known_no_event():
    x = fixture(stochrsi_cross_location="OVERBOUGHT")
    score = technical_score(x, 20, 3, LongCallConfig())
    assert next(c for c in score.components if c.name == "recent_bullish_cross").earned_points == 3
    x.daily.values["stochrsi_kd_event"].value = None
    assert evaluate_long_call(x, LongCallConfig())[0].state == "DEVELOPING"
    assert (
        next(
            c
            for c in technical_score(x, 20, 3, LongCallConfig()).components
            if c.name == "recent_bullish_cross"
        ).earned_points
        == 0
    )
    del x.daily.values["stochrsi_kd_event"]
    assert (
        next(
            c
            for c in technical_score(x, 20, 3, LongCallConfig()).components
            if c.name == "recent_bullish_cross"
        ).earned_points
        is None
    )


def test_first_and_ordinary_bounces_are_independent():
    x = fixture()
    for n in (50, 100, 200):
        x.daily.values[f"ema{n}_advance_episode"].value["first_retest"] = False
        x.daily.values[f"ema{n}_advance_episode"].value["cluster_number"] = 2
    results = evaluate_long_call(x, LongCallConfig())
    assert results[1].state == "TECHNICAL_CONFIRMATION"
    assert results[3].state == "NO_SETUP"
    assert results[4].state == results[5].state == "TECHNICAL_CONFIRMATION"


def test_breakout_frozen_prior_high_and_volume_boundary():
    x = fixture(close=103, open=102, high=103, low=101, rvol20=1.5)
    results = evaluate_long_call(x, LongCallConfig())
    assert results[2].state == "TECHNICAL_CONFIRMATION"
    assert results[2].evidence["resistance"] == 102
    assert results[2].score.configured_max == 80
    x.daily.values["rvol20"].value = 1.499
    assert evaluate_long_call(x, LongCallConfig())[2].state == "NO_SETUP"
    x.daily.values["rvol20"].value = 1.5
    del x.daily.values["previous_stochrsi_k"]
    assert evaluate_long_call(x, LongCallConfig())[2].state == "NOT_EVALUABLE"


def test_seed_warning_and_target_causality():
    x = fixture()
    x.daily.values["ema200_slope10"].mature = False
    x.daily.values["prior_swing_high"].value["known_at"] = "2026-10-14"
    result = evaluate_long_call(x, LongCallConfig())[0]
    assert any("SEED_SENSITIVE" in w for w in result.warnings)
    assert result.thesis.selected_target is None
    x.daily.values["prior_swing_high"].value["known_at"] = "2026-10-12"
    cfg = LongCallConfig(target_date=date(2026, 12, 1), invalidation_horizon_days=10)
    assert evaluate_long_call(x, cfg)[0].thesis.status == "SCENARIO_READY"


def test_config_validation_and_fingerprint():
    for kwargs in ({"seed_policy": "reject"}, {"ema20_outer_distance": 2}, {"typo": 1}):
        with pytest.raises(ValidationError):
            LongCallConfig(**kwargs)
    assert LongCallConfig().fingerprint != LongCallConfig(cross_max_age=4).fingerprint
    assert len(SetupType) == 6


def test_weights_reserved_budget_and_rank_coverage():
    from traderadar.strategies.config import ScoreWeights
    from traderadar.strategies.scoring import rank_key

    with pytest.raises(ValidationError):
        ScoreWeights(location=26)
    cfg = LongCallConfig(core_weights=ScoreWeights(location=20, trend=5))
    full = evaluate_long_call(fixture(), cfg)[0]
    partial_input = fixture()
    del partial_input.daily.values["ema100_slope10"]
    partial = evaluate_long_call(partial_input, cfg)[0]
    assert full.score.configured_max == sum(c.maximum for c in full.score.components)
    assert rank_key(full) < rank_key(partial)
    assert cfg.fingerprint != LongCallConfig().fingerprint


@pytest.mark.parametrize("period", [100, 200])
def test_long_bounce_distance_and_target_specific_trend(period):
    x = fixture(**{f"ema{period}_distance_pct": 10})
    result = evaluate_long_call(x, LongCallConfig())[4 if period == 100 else 5]
    assert result.state == "DEVELOPING"
    slope_components = [
        c.name for c in result.score.components if c.name.startswith("ema") and "slope10" in c.name
    ]
    assert slope_components.count(f"ema{period}_slope10") == 1
    x.daily.values[f"ema{period}_distance_pct"].value = 10.001
    assert evaluate_long_call(x, LongCallConfig())[4 if period == 100 else 5].state == "NO_SETUP"


def test_retired_unknown_episode_and_input_immutability():
    x = fixture()
    before = x.model_dump_json()
    evaluate_long_call(x, LongCallConfig())
    assert x.model_dump_json() == before
    x.daily.values["ema50_advance_episode"].value = None
    assert evaluate_long_call(x, LongCallConfig())[3].state == "NO_SETUP"
    x.daily.values["ema50_advance_episode"].status = "WARMUP"
    assert evaluate_long_call(x, LongCallConfig())[3].state == "NOT_EVALUABLE"


def test_target_source_precedence_and_cached_high_label():
    x = fixture(
        cached_history_high={
            "price": 105,
            "source_id": "cache",
            "known_at": "2026-10-12",
            "price_basis": "PROVIDER_SPLIT_ONLY_V1",
        }
    )
    result = evaluate_long_call(x, LongCallConfig())[0]
    assert result.thesis.selected_target.kind == "CONFIRMED_SWING_HIGH"
    del x.daily.values["prior_swing_high"]
    result = evaluate_long_call(x, LongCallConfig())[0]
    assert result.thesis.selected_target.kind == "CACHED_HISTORY_HIGH"
    assert result.thesis.selected_target.price == 105


@pytest.mark.parametrize(
    "event",
    [
        {"direction": "ABOVE", "age_sessions": 6, "k": 10, "d": 9},
        {"direction": "BELOW", "age_sessions": 0, "k": 10, "d": 9},
    ],
)
def test_stale_and_bearish_cross_fail_confirmation(event):
    result = evaluate_long_call(fixture(stochrsi_kd_event=event), LongCallConfig())[0]
    assert result.state == "DEVELOPING"
    assert (
        next(c for c in result.score.components if c.name == "recent_bullish_cross").earned_points
        == 0
    )


@pytest.mark.parametrize("distance,points", [(0, 15), (1.5, 7.5), (3, 0), (-3, 0)])
def test_proximity_curve_exact(distance, points):
    score = technical_score(fixture(ema20_distance_pct=distance), 20, 3, LongCallConfig())
    assert (
        next(c for c in score.components if c.name == "target_proximity").earned_points
        == points * 0.4
    )


@pytest.mark.parametrize("rvol,points", [(0.5, 0), (1, 3), (1.5, 6), (3, 6)])
def test_rvol_curve_exact(rvol, points):
    score = technical_score(fixture(rvol20=rvol), 20, 3, LongCallConfig())
    assert (
        next(c for c in score.components if c.name == "rvol_participation").earned_points
        == points * 0.5
    )


def test_event_time_oversold_boundary_and_false_zero_available():
    x = fixture(
        stochrsi_kd_event={"direction": "ABOVE", "age_sessions": 5, "k": 20, "d": 19},
        ema50_slope10=0,
    )
    score = technical_score(x, 20, 3, LongCallConfig())
    assert (
        next(c for c in score.components if c.name == "recent_bullish_cross").earned_points == 1.5
    )
    component = next(c for c in score.components if c.name == "ema50_slope10")
    assert component.earned_points == 0 and component.available
    assert score.available_max == 80


def test_breakout_buffer_exact_is_not_breakout():
    result = evaluate_long_call(fixture(close=102 * 1.005), LongCallConfig())[2]
    assert result.state == "NO_SETUP"


def test_shared_momentum_event_payload_drives_core_confirmation():
    from traderadar.features.momentum import event

    x = fixture()
    days = [x.signal_session - timedelta(days=i) for i in range(5, -1, -1)]
    emitted = {}
    # Both actual engine events are bullish; historical KD crossing is oversold.
    event([8, 10, 15, 21, 25, 30], [9, 9, 12, 18, 22, 25], days, "stochrsi_cross", emitted)
    event([8, 10, 15, 21, 25, 30], [20.0] * 6, days, "stochrsi_cross20", emitted)
    assert emitted["stochrsi_kd_event"].value["direction"] == "BULLISH"
    x.daily.values.update(emitted)
    result = evaluate_long_call(x, LongCallConfig())[0]
    assert result.state == "TECHNICAL_CONFIRMATION"
    assert result.score.earned_points == 80
    event([8, 10, 15, 21, 25, 20], [9, 9, 12, 18, 22, 25], days, "stochrsi_cross", emitted)
    x.daily.values.update(emitted)
    result = evaluate_long_call(x, LongCallConfig())[0]
    assert result.state == "DEVELOPING"
    assert "LATEST_CROSS_BEARISH" in result.warnings


def test_negative_invalidation_never_scenario_ready():
    cfg = LongCallConfig(
        invalidation_atr_buffer=100, target_date=date(2026, 12, 1), invalidation_horizon_days=10
    )
    result = evaluate_long_call(fixture(), cfg)[0]
    assert result.thesis.invalidation_price < 0
    assert result.thesis.status == "INCOMPLETE"
    assert "VALID_INVALIDATION_UNAVAILABLE" in result.thesis.missing_inputs


def test_past_target_date_and_optional_reconstructed_evidence():
    x = fixture()
    x.daily.reconstructed = False
    x.weekly = x.daily.model_copy(deep=True, update={"timeframe": "1w", "reconstructed": True})
    result = evaluate_long_call(
        x, LongCallConfig(target_date=x.signal_session, invalidation_horizon_days=10)
    )[0]
    assert result.reconstructed is True
    assert result.thesis.status == "INCOMPLETE"
    assert "EXPLICIT_FUTURE_TARGET_DATE_UNAVAILABLE" in result.thesis.missing_inputs


@pytest.mark.parametrize("age,extension,points", [(0, 0, 20), (2, 0.5, 14), (3, 1, 6), (8, 2, 0)])
def test_first_confirmation_clock_and_extension(age, extension, points):
    x = fixture(
        ema20_entry_timing={
            "stage": "EARLY_REVERSAL",
            "touch_session": "2026-10-01",
            "confirmation_age": age,
            "move_since_confirmation_atr": extension,
        }
    )
    result = evaluate_long_call(x, LongCallConfig())[0]
    assert (
        sum(
            c.earned_points or 0 for c in result.score.components if c.name.startswith("freshness_")
        )
        == points
    )
    if age > 2 or extension > 1:
        assert result.state == "DEVELOPING"
        assert result.phase == "RECOVERED_EXTENDED"
        assert "RECOVERED_EXTENDED_WATCH_ONLY" in result.warnings


def test_recent_rsi_and_later_pullback_cannot_refresh_recovered_clock():
    old = fixture(
        ema20_entry_timing={
            "stage": "RECOVERED_EXTENDED",
            "touch_session": "2026-10-01",
            "confirmation_age": 8,
            "move_since_confirmation_atr": 0.2,
        },
        stochrsi_kd_event={"direction": "BULLISH", "age_sessions": 0, "k": 10, "d": 9},
    )
    recovered = evaluate_long_call(old, LongCallConfig())[0]
    fresh = evaluate_long_call(fixture(), LongCallConfig())[0]
    assert recovered.state == "DEVELOPING"
    assert recovered.evidence["entry_timing"]["confirmation_age"] == 8
    from traderadar.strategies.scoring import rank_key

    assert rank_key(fresh) < rank_key(recovered)


def test_invalidated_no_qualify_and_unknown_components_null():
    invalid = fixture(
        ema20_entry_timing={
            "stage": "INVALIDATED",
            "confirmation_age": 1,
            "move_since_confirmation_atr": -2,
        }
    )
    assert evaluate_long_call(invalid, LongCallConfig())[0].state == "NO_SETUP"
    score = technical_score(invalid, 20, 3, LongCallConfig())
    assert all(c.earned_points == 0 for c in score.components if c.name.startswith("freshness_"))
    x = fixture()
    for key in ("smc_latest_break", "smc_latest_sweep", "smc_range_position", "ema20_entry_timing"):
        del x.daily.values[key]
    score = technical_score(x, 20, 3, LongCallConfig())
    assert score.available_max == 40
    assert score.coverage == 0.5
    assert all(
        c.earned_points is None
        for c in score.components
        if c.name.startswith(("smc_", "freshness_"))
    )


@pytest.mark.parametrize(
    "kind,age,invalidated,points",
    [
        ("BOS", 0, False, 10),
        ("CHOCH", 3, False, 5),
        ("INITIAL_BREAK", 0, False, 5),
        ("BOS", 6, False, 0),
        ("BOS", 0, True, 0),
    ],
)
def test_single_structural_bucket_bounded(kind, age, invalidated, points):
    score = technical_score(
        fixture(
            smc_latest_break={
                "direction": "BULLISH",
                "age": age,
                "event_type": kind,
                "invalidated": invalidated,
            }
        ),
        20,
        3,
        LongCallConfig(),
    )
    assert (
        next(c for c in score.components if c.name == "smc_structural_break").earned_points
        == points
    )
    assert sum(c.maximum for c in score.components) == 80
    assert 0 <= score.earned_points <= 80


def test_custom_strategy_freshness_reclassifies_feature_default_phase():
    x = fixture(
        ema20_entry_timing={
            "stage": "RECOVERED_EXTENDED",
            "confirmation_age": 3,
            "move_since_confirmation_atr": 1.2,
        }
    )
    cfg = LongCallConfig(freshness_max_age=3, freshness_max_extension_atr=1.5)
    result = evaluate_long_call(x, cfg)[0]
    assert result.phase == "EARLY_REVERSAL"
    assert result.state == "TECHNICAL_CONFIRMATION"
    result = evaluate_long_call(fixture(), LongCallConfig(freshness_max_age=0))[0]
    assert result.phase == "EARLY_REVERSAL"
    x = fixture(
        ema20_entry_timing={
            "stage": "EARLY_REVERSAL",
            "confirmation_age": 1,
            "move_since_confirmation_atr": 0.5,
        }
    )
    result = evaluate_long_call(x, LongCallConfig(freshness_max_age=0))[0]
    assert result.phase == "RECOVERED_EXTENDED"
    assert result.state == "DEVELOPING"


@pytest.mark.parametrize("last_close,stage", [(102, "RECOVERED"), (108, "EXTENDED")])
def test_real_timing_feature_recovered_and_extended_are_watch_only(last_close, stage):
    from traderadar.features.contracts import FeatureConfig
    from traderadar.features.entry_timing import entry_timing
    from traderadar.strategies.scoring import rank_key

    x = fixture()
    closes = [100] * 20 + [101, 102, 101, 102, last_close]
    rows = [
        FeatureBar(
            session_date=x.signal_session - timedelta(days=len(closes) - 1 - i),
            open=c - 0.2,
            high=c + 1,
            low=c - 1,
            close=c,
            volume=100,
        )
        for i, c in enumerate(closes)
    ]
    features = entry_timing(rows, FeatureConfig(), {})
    assert features["ema20_entry_timing"].value["stage"] == stage
    assert features["ema20_entry_timing"].value["confirmation_age"] == 5
    x.daily.values.update(features)
    old = evaluate_long_call(x, LongCallConfig())[0]
    fresh = evaluate_long_call(fixture(), LongCallConfig())[0]
    assert old.phase == "RECOVERED_EXTENDED"
    assert old.state == "DEVELOPING"
    assert "RECOVERED_EXTENDED_WATCH_ONLY" in old.warnings
    assert rank_key(fresh) < rank_key(old)
    permissive = evaluate_long_call(
        x, LongCallConfig(freshness_max_age=5, freshness_max_extension_atr=10)
    )[0]
    assert permissive.phase == "EARLY_REVERSAL"
    assert permissive.state == "TECHNICAL_CONFIRMATION"


def momentum_components(inputs, *, breakout=False):
    names = {
        "recent_bullish_cross",
        "k_recovery_above20",
        "current_kd_relationship",
        "k_rising",
        "k_above_d",
        "k_below80",
        "rsi14_rising",
        "rsi14_healthy_range",
        "macd_histogram_improving",
        "recent_bullish_macd_cross",
    }
    return {
        c.name: c
        for c in technical_score(
            inputs, 20, 3, LongCallConfig(), breakout=breakout, resistance=99
        ).components
        if c.name in names
    }


@pytest.mark.parametrize("breakout", [False, True])
def test_momentum_budget_and_negative_histogram_recovery(breakout):
    components = momentum_components(fixture(), breakout=breakout)
    assert sum(c.maximum for c in components.values()) == 10
    assert sum(c.earned_points for c in components.values()) == 10
    assert components["macd_histogram_improving"].earned_points == 2
    assert components["rsi14_rising"].earned_points == 1


@pytest.mark.parametrize("rsi,points", [(39.99, 0), (40, 1), (65, 1), (65.01, 0)])
def test_rsi14_range_boundaries(rsi, points):
    assert momentum_components(fixture(rsi14=rsi))["rsi14_healthy_range"].earned_points == points


@pytest.mark.parametrize("age,points", [(0, 1), (1, 1), (2, 0), (3, 0)])
def test_macd_bullish_cross_uses_two_candle_window(age, points):
    inputs = fixture(macd_signal_cross_event={"direction": "BULLISH", "age_sessions": age})
    assert momentum_components(inputs)["recent_bullish_macd_cross"].earned_points == points


@pytest.mark.parametrize(
    "key,component",
    [
        ("rsi14_previous2", "rsi14_rising"),
        ("macd_histogram_previous2", "macd_histogram_improving"),
        ("macd_signal_cross_event", "recent_bullish_macd_cross"),
    ],
)
def test_missing_momentum_history_is_unknown(key, component):
    inputs = fixture()
    del inputs.daily.values[key]
    assert momentum_components(inputs)[component].earned_points is None


def test_two_candle_rises_are_strict_and_macd_known_no_cross_is_zero():
    components = momentum_components(
        fixture(rsi14_previous=55, macd_histogram_previous=-0.1, macd_signal_cross_event=None)
    )
    assert components["rsi14_rising"].earned_points == 0
    assert components["macd_histogram_improving"].earned_points == 0
    assert components["recent_bullish_macd_cross"].earned_points == 0


def test_actual_momentum_features_interoperate_with_scoring():
    from math import sin

    from traderadar.features.momentum import momentum

    closes = [100 + i / 10 + 5 * sin(i / 4) for i in range(90)]
    dates = [date(2026, 1, 1) + timedelta(days=i) for i in range(len(closes))]
    inputs = fixture()
    inputs.daily.values.update(momentum(closes, dates))
    components = momentum_components(inputs)
    expected_rsi = [momentum(closes[:n], dates[:n])["rsi14"].value for n in (90, 89, 88)]
    expected_hist = [momentum(closes[:n], dates[:n])["macd_histogram"].value for n in (90, 89, 88)]
    assert components["rsi14_rising"].value == expected_rsi
    assert components["macd_histogram_improving"].value == expected_hist
    assert components["recent_bullish_macd_cross"].available
    inputs.daily.values.update(momentum(closes[:15], dates[:15]))
    components = momentum_components(inputs)
    assert components["rsi14_healthy_range"].available
    assert not components["rsi14_rising"].available
    assert not components["macd_histogram_improving"].available
    assert not components["recent_bullish_macd_cross"].available


def test_bollinger_scores_have_five_point_core_budget_and_no_breakout_reward():
    inputs = fixture()
    core = technical_score(inputs, 20, 3, LongCallConfig())
    bb = [c for c in core.components if c.name.startswith("bb_")]
    assert sum(c.maximum for c in bb) == sum(c.earned_points for c in bb) == 5
    assert not any(
        c.name.startswith("bb_")
        for c in technical_score(
            inputs, 20, 3, LongCallConfig(), breakout=True, resistance=99
        ).components
    )
    inputs.daily.values["bollinger_pullback"].value = {
        "lower_half": None,
        "rejection": None,
        "follow_through": None,
    }
    unknown = technical_score(inputs, 20, 3, LongCallConfig())
    assert unknown.available_max == 75
    assert all(c.earned_points is None for c in unknown.components if c.name.startswith("bb_"))


def test_actual_bollinger_features_interoperate_with_core_score():
    from traderadar.features.bollinger import bollinger

    candles = [
        FeatureBar(
            session_date=date(2026, 1, 1) + timedelta(days=i),
            open=100,
            high=103,
            low=97,
            close=98 if i % 2 else 102,
            volume=100,
        )
        for i in range(21)
    ]
    candles[-2] = candles[-2].model_copy(update={"low": 96, "high": 100, "close": 99})
    candles[-1] = candles[-1].model_copy(update={"open": 98, "close": 99})
    inputs = fixture()
    inputs.daily.values.update(bollinger(candles))
    components = {
        c.name: c
        for c in technical_score(inputs, 20, 3, LongCallConfig()).components
        if c.name.startswith("bb_")
    }
    assert components["bb_lower_band_rejection"].earned_points == 2
    assert components["bb_follow_through"].earned_points == 2
    assert components["bb_lower_half"].earned_points == 1
    inputs.daily.values.update(bollinger(candles[:19]))
    assert all(
        c.earned_points is None
        for c in technical_score(inputs, 20, 3, LongCallConfig()).components
        if c.name.startswith("bb_")
    )
