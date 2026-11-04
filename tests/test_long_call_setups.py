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
        previous_stochrsi_k=20,
        ema_ordering="BULLISH",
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
        security_id=1, symbol="ABC", signal_session=session, daily=snapshot, bars=bars
    )


def test_six_families_and_honest_score():
    results = evaluate_long_call(fixture(), LongCallConfig())
    assert len(results) == 6
    assert results[0].state == ScanState.TECHNICAL_CONFIRMATION
    assert results[0].score.earned_points == 75
    assert results[0].score.available_max == 75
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
    assert a.score.available_max == 72
    c = next(c for c in a.score.components if c.name == "ema200_slope10")
    assert c.earned_points is None and not c.available
    assert a.score.deferred_max == 25
    assert evaluate_long_call(x, LongCallConfig())[-1].state == "TECHNICAL_CONFIRMATION"
    del x.daily.values["ema200"]
    assert evaluate_long_call(x, LongCallConfig())[-1].state == "NOT_EVALUABLE"


def test_event_time_location_and_known_no_event():
    x = fixture(stochrsi_cross_location="OVERBOUGHT")
    score = technical_score(x, 20, 3, LongCallConfig())
    assert next(c for c in score.components if c.name == "recent_bullish_cross").earned_points == 10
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
    assert results[2].score.configured_max == 75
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
    cfg = LongCallConfig(core_weights=ScoreWeights(location=20, trend=25))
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
    assert next(c for c in score.components if c.name == "target_proximity").earned_points == points


@pytest.mark.parametrize("rvol,points", [(0.5, 0), (1, 3), (1.5, 6), (3, 6)])
def test_rvol_curve_exact(rvol, points):
    score = technical_score(fixture(rvol20=rvol), 20, 3, LongCallConfig())
    assert (
        next(c for c in score.components if c.name == "rvol_participation").earned_points == points
    )


def test_event_time_oversold_boundary_and_false_zero_available():
    x = fixture(
        stochrsi_kd_event={"direction": "ABOVE", "age_sessions": 5, "k": 20, "d": 19},
        ema50_slope10=0,
    )
    score = technical_score(x, 20, 3, LongCallConfig())
    assert next(c for c in score.components if c.name == "recent_bullish_cross").earned_points == 5
    component = next(c for c in score.components if c.name == "ema50_slope10")
    assert component.earned_points == 0 and component.available
    assert score.available_max == 75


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
    assert result.score.earned_points == 75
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
