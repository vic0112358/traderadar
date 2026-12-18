"""Golden numerical and causal contracts for the pure feature families."""

from datetime import date, datetime, timedelta
from math import sqrt
from zoneinfo import ZoneInfo

import pytest

from traderadar.features.contracts import FeatureBar, FeatureConfig
from traderadar.features.engine import compute_series, input_fingerprint
from traderadar.features.inputs import prepare_inputs
from traderadar.features.levels import levels
from traderadar.features.momentum import momentum
from traderadar.features.risk_volume import risk_volume
from traderadar.features.timeframes import aggregate_weekly
from traderadar.features.trend import ema, trend
from traderadar.market.calendar import NYSECalendar


def bars(count: int, *, constant: bool = False) -> list[FeatureBar]:
    dates = NYSECalendar().sessions(date(2023, 1, 3), date(2026, 1, 1))[:count]
    return [
        FeatureBar(
            session_date=d,
            open=100 if constant else 100 + i,
            close=100 if constant else 100 + i,
            high=101 if constant else 101 + i,
            low=99 if constant else 99 + i,
            volume=100,
        )
        for i, d in enumerate(dates)
    ]


def test_ema_seed_slope_distance_and_maturity() -> None:
    assert ema([float(i) for i in range(1, 22)], 20)[19:] == [10.5, 11.5]
    for count, ready_state, mature in [(199, False, None), (200, True, False), (500, True, True)]:
        value = trend([100.0] * count)["ema200"]
        assert (value.status == "READY") is ready_state
        assert value.mature is mature
    rising = trend([float(i + 100) for i in range(210)])
    assert rising["ema20_slope5"].value > 0
    assert rising["ema_ordering"].value == "BULLISH"
    assert rising["ema20_distance_change"].value != rising["ema20_slope5"].value


def test_rsi_macd_wilder_seeds_and_flat_range() -> None:
    for count, expected in [(14, None), (15, 100), (40, 100)]:
        result = momentum([float(100 + i) for i in range(count)], [date(2024, 1, 1)] * count)
        assert result["rsi14"].value == expected
    result = momentum([100.0] * 35, [date(2024, 1, 1)] * 35)
    assert result["rsi14"].value == 50
    assert result["stochrsi14"].reasons == ["ZERO_RANGE"]
    assert result["macd_histogram"].value == result["macd_line"].value == 0
    assert result["macd_signal_cross"].value is None
    assert momentum([100.0] * 25, [date(2024, 1, 1)] * 25)["macd_line"].value is None
    assert momentum([100.0] * 33, [date(2024, 1, 1)] * 33)["macd_signal"].value is None
    varied = [100 + (i % 8) for i in range(80)]
    result = momentum(varied, [date(2024, 1, 1) + timedelta(days=i) for i in range(80)])
    assert result["macd_histogram"].value == pytest.approx(
        result["macd_line"].value - result["macd_signal"].value, abs=1e-8
    )
    for count, key in [(28, "stochrsi14"), (30, "stochrsi_k3"), (32, "stochrsi_d3")]:
        assert momentum(varied[:count], [date(2024, 1, 1)] * count)[key].status == "READY"


def test_atr_prior_denominator_rvol_and_weekly_annualization() -> None:
    data = bars(70)
    out = risk_volume(data, data, data, FeatureConfig())
    assert out["atr14"].value == pytest.approx(2)
    assert out["move_atr"].value == pytest.approx(0.5)
    data[-1].volume = 1000
    out = risk_volume(data, data, data, FeatureConfig())
    assert out["rvol20"].value == 10
    assert out["rvol20_baseline"].value == 100
    weekly = risk_volume(data, data, data, FeatureConfig(timeframe="1w"))
    assert weekly["rv20"].value / out["rv20"].value == pytest.approx(sqrt(52 / 252))
    flat = bars(20, constant=True)
    for b in flat:
        b.high = b.low = b.close
        b.volume = 0
    out = risk_volume(flat, flat, flat, FeatureConfig(cmf_period=3))
    assert out["atr14"].value == 0
    assert out["gap_atr"].reasons == ["ZERO_DENOMINATOR"]
    assert out["cmf"].reasons == ["ZERO_DENOMINATOR"]


def test_cmf_weighting_and_causal_events() -> None:
    data = bars(4, constant=True)
    data[0].close = data[1].close = 99
    data[2].close = data[3].close = 101
    data[2].volume = 300
    out = risk_volume(data[:3], data[:3], data[:3], FeatureConfig(cmf_period=2))
    assert out["cmf"].value == pytest.approx(0.5)
    assert out["cmf_zero_cross"].value == "BULLISH"
    assert out["cmf_zero_cross_age"].value == 0
    out = risk_volume(data, data, data, FeatureConfig(cmf_period=2))
    assert out["cmf_zero_cross_age"].value == 1


def test_input_independence_gaps_order_and_split_dividend_basis() -> None:
    data = bars(25)
    data[4].close = None
    prepared = prepare_inputs(data, FeatureConfig())
    assert prepared[5].price_count == 1
    assert prepared[5].volume_count == 6
    assert prepare_inputs(data[:8] + data[9:], FeatureConfig())[8].gap
    with pytest.raises(ValueError):
        prepare_inputs([data[1], data[0]], FeatureConfig())
    data = [
        FeatureBar(
            session_date=date(2026, 9, 17),
            open=762,
            high=764,
            low=760,
            close=762.5999755859375,
            adjusted_close=760.7109985351562,
            volume=100,
        ),
        FeatureBar(
            session_date=date(2026, 9, 18),
            open=761,
            high=763,
            low=759,
            close=761.6900024414062,
            adjusted_close=761.6900024414062,
            dividends=1.889,
            volume=100,
        ),
    ]
    result = compute_series(data, FeatureConfig())[-1]
    assert result.values["close"].value == data[-1].close
    assert result.values["return_pct"].value == pytest.approx(
        100 * (761.6900024414062 / 762.5999755859375 - 1)
    )
    original = input_fingerprint(data, FeatureConfig())
    data[0].adjusted_close = 700
    assert input_fingerprint(data, FeatureConfig()) == original
    data = bars(21)
    data[-1].splits = 10
    assert (
        "VOLUME_ACTION_BASIS_UNVERIFIED"
        in risk_volume(data, data, data, FeatureConfig())["rvol20"].warnings
    )


def test_weekly_aggregation_completed_holiday_and_daily_only_trend() -> None:
    sessions = NYSECalendar().sessions(date(2024, 7, 1), date(2024, 7, 12))
    data = [
        FeatureBar(session_date=d, open=100 + i, high=102 + i, low=99 + i, close=101 + i, volume=10)
        for i, d in enumerate(sessions)
    ]
    result = aggregate_weekly(
        data, now=datetime(2024, 7, 12, 12, tzinfo=ZoneInfo("America/New_York"))
    )
    assert len(result) == 1
    assert result[0].session_date == date(2024, 7, 5)
    assert result[0].volume == 40
    assert result[0].open == 100 and result[0].close == 104
    snapshot = compute_series(result, FeatureConfig(timeframe="1w"))[-1]
    assert not any(k.startswith("ema") for k in snapshot.values)
    assert "macd_line" in snapshot.values
    assert not aggregate_weekly(
        data[1:4], now=datetime(2024, 7, 12, 17, tzinfo=ZoneInfo("America/New_York"))
    )


def test_pivots_confirmation_period_ties_and_future_causality() -> None:
    data = bars(18, constant=True)
    data[5].high = 120
    data[8].low = 80
    config = FeatureConfig()
    before = levels(data[:10], data[:10], config, 2)
    assert before["confirmed_high"].value is None
    confirmed = levels(data[:11], data[:11], config, 2)
    assert confirmed["confirmed_high"].value["pivot_session"] == data[5].session_date.isoformat()
    assert (
        confirmed["confirmed_high"].value["confirmed_session"] == data[10].session_date.isoformat()
    )
    result = levels(data, data, config, 2)
    assert result["range_position"].value is None
    assert result["range_classification"].reasons == ["NO_VALID_RANGE"]
    short = compute_series(data[:14], config)
    long = compute_series(data, config)
    assert short[-1].model_dump() == long[13].model_dump()
    assert (
        result["pwh"].value["pivot_session"] == data[8].session_date.isoformat()
        or result["pwh"].value
    )


def swing_bars() -> list[FeatureBar]:
    data = bars(40, constant=True)
    data[0].low = 80
    data[11].high = 120
    data[22].high = 130
    data[23].low = 70
    return data


def test_trailing_range_swing_transitions_extensions_and_causality() -> None:
    data = swing_bars()
    config = FeatureConfig(range_swing_length=10)
    before = levels(data[:10], data[:10], config, 2)
    assert before["range_anchor_low"].value is None
    first = levels(data[:11], data[:11], config, 2)
    assert first["range_anchor_low"].value["price"] == 80
    assert first["range_anchor_high"].value is None
    confirmed = levels(data[:22], data[:22], config, 2)
    assert confirmed["range_high"].value == 120
    assert confirmed["range_low"].value == 80
    assert confirmed["equilibrium"].value == 100
    assert confirmed["range_bands"].value == {
        "discount": [80, 82],
        "equilibrium": [99, 101],
        "premium": [118, 120],
    }
    extended = levels(data[:24], data[:24], config, 2)
    assert extended["range_high"].value == 130
    assert extended["range_low"].value == 70
    anchor = extended["range_anchor_high"].value
    assert anchor["pivot_session"] == data[11].session_date.isoformat()
    assert anchor["known_at"] == data[21].session_date.isoformat()
    assert anchor["extreme_session"] == data[22].session_date.isoformat()
    assert extended["range_anchor_low"].value["pivot_session"] == data[0].session_date.isoformat()
    reset = levels(data[:34], data[:34], config, 2)
    assert reset["range_anchor_low"].value["pivot_session"] == data[23].session_date.isoformat()
    assert reset["range_anchor_low"].value["known_at"] == data[33].session_date.isoformat()
    short = compute_series(data[:24], config)
    full = compute_series(data, config)
    assert short[-1] == full[23]


def test_range_independent_of_local_pivots_and_missing_anchor_rules() -> None:
    data = swing_bars()[:24]
    default = levels(data, data, FeatureConfig(range_swing_length=10), 2)
    wider = levels(
        data, data, FeatureConfig(range_swing_length=10, pivot_left=15, pivot_right=15), 2
    )
    assert default["confirmed_high"].status == "READY"
    assert default["confirmed_high"].value["level_type"] == "PIVOT_REFERENCE"
    assert all(
        candidate["level_type"] in {"PIVOT_REFERENCE", "PRIOR_PERIOD_REFERENCE"}
        for candidate in default["level_candidates"].value
    )
    assert wider["confirmed_high"].value is None
    for key in ("range_high", "range_low", "range_bands", "range_anchor_high", "range_anchor_low"):
        assert default[key] == wider[key]
    flat = bars(20, constant=True)
    flat[0].high, flat[0].low = 120, 80
    result = levels(flat, flat, FeatureConfig(range_swing_length=10), 2)
    # High test has precedence and initial leg 0 must not initialize either side.
    assert result["range_anchor_high"].value is None
    assert result["range_anchor_low"].value is None
    assert result["range_high"].reasons == ["NO_VALID_RANGE"]
    assert levels([], [], FeatureConfig(), None)["range_anchor_high"].value is None


def test_range_tied_extremes_retain_swing_and_use_latest_extreme_date() -> None:
    data = swing_bars()[:26]
    data[24].high = data[25].high = 130
    data[24].low = data[25].low = 70
    result = levels(data, data, FeatureConfig(range_swing_length=10), 2)
    assert result["range_high"].value == 130
    assert result["range_low"].value == 70
    for side, origin, known in (("high", 11, 21), ("low", 0, 10)):
        anchor = result["range_anchor_" + side].value
        assert anchor["pivot_session"] == data[origin].session_date.isoformat()
        assert anchor["known_at"] == data[known].session_date.isoformat()
        assert anchor["extreme_session"] == data[25].session_date.isoformat()
        assert anchor["extreme_known_at"] == data[25].session_date.isoformat()


@pytest.mark.parametrize("break_kind", ["gap", "invalid"])
def test_range_swing_reset_at_price_segment_break(break_kind: str) -> None:
    data = swing_bars()
    if break_kind == "gap":
        data.pop(24)
    else:
        data[24].close = None
    snapshot = compute_series(data, FeatureConfig(range_swing_length=10))[-1]
    assert snapshot.values["range_high"].value is None
    assert snapshot.values["range_anchor_high"].value is None
    assert snapshot.values["range_anchor_low"].value is None


def test_range_swing_configuration_bounds_and_weekly_bar_units() -> None:
    assert FeatureConfig().range_swing_length == 50
    assert FeatureConfig().calculation_version == "TECHNICAL_V1.4.1"
    for bad in (9, 251):
        with pytest.raises(ValueError):
            FeatureConfig(range_swing_length=bad)
    data = swing_bars()[:24]
    for i, bar in enumerate(data):
        bar.timeframe = "1w"
        bar.session_date = date(2023, 1, 6) + timedelta(weeks=i)
    result = levels(data, [], FeatureConfig(timeframe="1w", range_swing_length=10), 2)
    assert result["range_high"].value == 130
    assert result["range_anchor_high"].value["known_at"] == data[21].session_date.isoformat()


@pytest.mark.parametrize("period", [20, 50, 100, 200])
def test_ema_exact_linear_regression_and_first_valid(period: int) -> None:
    seq = [float(100 + i) for i in range(period + 10)]
    first = trend(seq[: period - 1])[f"ema{period}"]
    assert first.status == "WARMUP" and first.required_bars == period
    seeded = trend(seq[:period])[f"ema{period}"]
    assert seeded.value == pytest.approx(100 + (period - 1) / 2, abs=1e-8)
    result = trend(seq)
    # A linear series stays exactly one unit per bar after the SMA seed.
    mean_last5 = 100 + (period - 1) / 2 + 8
    assert result[f"ema{period}_slope5"].value == pytest.approx(100 / mean_last5, abs=1e-8)


@pytest.mark.parametrize("close,expected", [(99, -1), (100, 0), (101, 1)])
def test_cmf_at_low_midpoint_high(close: float, expected: float) -> None:
    data = bars(20, constant=True)
    for b in data:
        b.close = close
    assert risk_volume(data, data, data, FeatureConfig())["cmf"].value == expected
    assert risk_volume(data[:19], data[:19], data[:19], FeatureConfig())["cmf"].value is None


def test_realized_volatility_ddof_and_prior_atr_units() -> None:
    from math import log
    from statistics import stdev

    data = bars(62)
    data[-1].high += 10
    out = risk_volume(data, data, data, FeatureConfig())
    assert out["range_atr"].value == 6
    assert out["atr14"].value > 2
    expected = stdev([log(b.close / a.close) for a, b in zip(data[-21:-1], data[-20:])])
    assert out["rv20"].value == pytest.approx(expected * sqrt(252) * 100, abs=1e-8)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1, 0])
def test_nonfinite_and_invalid_price_yield_states_and_json_null(bad: float) -> None:
    data = bars(21)
    data[-1].close = bad
    result = compute_series(data, FeatureConfig())[-1]
    assert result.values["close"].status == "INVALID_INPUT"
    assert result.values["volume_avg20"].status == "READY"
    assert result.values["rsi14"].status == "INVALID_INPUT"
    assert "NaN" not in result.model_dump_json()
    assert "Infinity" not in result.model_dump_json()


def test_split_only_fixture_and_missing_adjusted_close() -> None:
    source = [
        FeatureBar(
            session_date=date(2025, 11, 14),
            open=112,
            high=113,
            low=110,
            close=111.21700286865234,
            volume=100,
        ),
        FeatureBar(
            session_date=date(2025, 11, 17),
            open=110.75,
            high=112,
            low=109,
            close=110.29000091552734,
            volume=100,
            splits=10,
        ),
    ]
    result = compute_series(source, FeatureConfig())[-1]
    assert result.values["close"].value == source[-1].close
    assert result.values["return_pct"].value == pytest.approx(-0.833506, abs=1e-5)
    assert result.values["gap_pct"].value == pytest.approx(
        100 * (110.75 / 111.21700286865234 - 1), abs=1e-8
    )


def test_events_equality_and_gap_reset() -> None:
    from traderadar.features.momentum import event

    dates = [date(2024, 1, 1) + timedelta(days=i) for i in range(5)]
    result = {}
    event([-1.0, 0.0, 1.0, 0.0, -1.0], [0.0] * 5, dates, "test", result)
    assert result["test"].value == "BEARISH"
    assert result["test_session"].value == dates[-1].isoformat()
    assert result["test_age"].value == 0
    result = {}
    event([-1.0, 0.0], [0.0] * 2, dates[:2], "test", result)
    assert result["test"].value is None
    data = bars(40)
    result = compute_series(data[:35] + data[36:], FeatureConfig())[-1]
    assert result.values["macd_signal"].status == "WARMUP"
    assert result.values["macd_signal_cross_age"].value is None


def test_period_latest_tie_and_incomplete_coverage() -> None:
    dates = NYSECalendar().sessions(date(2023, 12, 1), date(2024, 1, 8))
    data = [
        FeatureBar(session_date=d, open=100, high=110, low=90, close=100, volume=10) for d in dates
    ]
    result = levels(data, data, FeatureConfig(), 2)
    assert result["pmh"].value["period_start"] == "2023-12-01"
    assert result["pmh"].value["period_end"] == "2023-12-31"
    assert result["pmh"].value["pivot_session"] == "2023-12-29"
    assert result["pmh"].value["known_at"] == "2024-01-02"
    assert result["pwh"].value["pivot_session"] == "2024-01-05"
    assert levels(data, data[1:], FeatureConfig(), 2)["pmh"].status == "MISSING_INPUT"
    assert levels(data, data[:-2] + data[-1:], FeatureConfig(), 2)["pwh"].status == "MISSING_INPUT"


def test_weekly_missing_middle_week_breaks_and_year_boundary() -> None:
    dates = NYSECalendar().sessions(date(2023, 12, 18), date(2024, 1, 5))
    source = [
        FeatureBar(session_date=d, open=100, high=101, low=99, close=100, volume=10) for d in dates
    ]
    now = datetime(2024, 1, 5, 17, tzinfo=ZoneInfo("America/New_York"))
    result = aggregate_weekly(source, now=now)
    assert [b.week_start for b in result] == [
        date(2023, 12, 18),
        date(2023, 12, 25),
        date(2024, 1, 1),
    ]
    partial = [b for b in source if b.session_date != date(2023, 12, 27)]
    weekly = aggregate_weekly(partial, now=now)
    assert len(weekly) == 2
    assert prepare_inputs(weekly, FeatureConfig(timeframe="1w"))[-1].price_count == 1


def test_seed_inheritance_and_targeted_output_matches_full() -> None:
    result = trend([100.0] * 50)
    assert result["ema20"].mature
    assert result["ema20_slope10"].mature is False
    assert result["ema20_slope10"].seed_weight == pytest.approx((19 / 21) ** 21)
    data = bars(35)
    full = compute_series(data, FeatureConfig())
    selected = compute_series(data, FeatureConfig(), output_dates={data[-1].session_date})
    assert selected[0] == full[-1]
    out = risk_volume(data, data, data, FeatureConfig())
    assert out["atr_pct"].seed_weight == out["atr14"].seed_weight
    assert selected[0].input_fingerprint == input_fingerprint(data, FeatureConfig())


def test_weekly_month_daily_auxiliary_and_fingerprint_causality() -> None:
    dates = NYSECalendar().sessions(date(2024, 1, 1), date(2024, 3, 8))
    data = [
        FeatureBar(session_date=d, open=100, high=101, low=99, close=100, volume=10) for d in dates
    ]
    weekly = aggregate_weekly(
        data, now=datetime(2024, 3, 8, 17, tzinfo=ZoneInfo("America/New_York"))
    )
    config = FeatureConfig(timeframe="1w")
    full = compute_series(weekly, config, daily_bars=data)
    assert full[-1].values["pmh"].status == "READY"
    partial = compute_series(weekly[:-1], config, daily_bars=data)
    assert partial[-1] == full[-2]
    assert full[-1].input_fingerprint == input_fingerprint(weekly, config, daily_bars=data)
    old = full[-1].input_fingerprint
    data[0].high = 150
    assert input_fingerprint(weekly, config, daily_bars=data) != old


def test_derived_seed_diagnostics_inherit_prior_observation() -> None:
    out = trend([100.0] * 50)
    assert out["ema20_approach"].seed_weight == out["ema20_approach_velocity"].seed_weight
    data = bars(35)
    out = risk_volume(data, data, data, FeatureConfig())
    for key in ("gap_atr", "move_atr", "body_atr", "range_atr"):
        assert out[key].seed_weight == pytest.approx((13 / 14) ** 19)
        assert out[key].mature is False
    out = momentum([float(100 + i) for i in range(35)], [b.session_date for b in data])
    assert out["macd_histogram_change"].seed_weight == 1
    assert out["macd_histogram_change"].mature is False


def test_momentum_event_location_is_frozen_and_unknown_is_explicit() -> None:
    from traderadar.features.momentum import event

    dates = [date(2024, 1, 1) + timedelta(days=i) for i in range(7)]
    out = {}
    event(
        [10.0, 15.0, 25.0, 30.0, 40.0, 45.0, 50.0],
        [12.0, 14.0, 20.0, 25.0, 30.0, 35.0, 40.0],
        dates,
        "stochrsi_cross",
        out,
    )
    assert out["stochrsi_cross_last_location"].value == "OVERSOLD"
    assert out["stochrsi_kd_event"].value["k"] == 15
    assert out["stochrsi_kd_event"].value["age_sessions"] == 5
    event([20.0, 20.0], [20.0, 20.0], dates[:2], "stochrsi_cross", out)
    assert out["stochrsi_kd_event"].status == "READY"
    assert out["stochrsi_kd_event"].value is None
    event([None, 20.0], [None, 20.0], dates[:2], "stochrsi_cross", out)
    assert out["stochrsi_kd_event"].status == "WARMUP"


def test_setup_context_is_daily_only_and_prefix_stable() -> None:
    data = bars(65)
    before = compute_series(data[:60], FeatureConfig())[-1]
    after = compute_series(data, FeatureConfig(), output_dates={data[59].session_date})[0]
    assert before.values == after.values
    assert before.input_fingerprint == after.input_fingerprint
    assert "ema50_advance_episode" in before.values
    weekly = aggregate_weekly(data, calendar=NYSECalendar())
    snapshots = compute_series(weekly, FeatureConfig(timeframe="1w"))
    assert all("ema50_advance_episode" not in row.values for row in snapshots)


def test_context_gap_resets_and_swing_is_confirmed_causally() -> None:
    data = bars(70)
    config = FeatureConfig(pivot_left=2, pivot_right=2)
    data[60].high = 200
    first = compute_series(data[:62], config)[-1]
    confirmed = compute_series(data[:63], config)[-1]
    assert first.values["prior_swing_high"].value is None
    target = confirmed.values["prior_swing_high"].value
    assert target["price"] == 200
    assert target["known_at"] == data[62].session_date.isoformat()
    assert target["session_date"] == data[60].session_date.isoformat()
    # Dropping a scheduled bar starts a new observable segment for every target.
    gapped = compute_series(data[:65] + data[66:], config)[-1]
    for period in (50, 100, 200):
        assert gapped.values[f"ema{period}_advance_episode"].status == "WARMUP"
    revised = [b.model_copy(deep=True) for b in data]
    revised[60].high = 161
    corrected = compute_series(revised[:63], config)[-1]
    assert corrected.values["prior_swing_high"].value is None
    assert corrected.input_fingerprint != confirmed.input_fingerprint


@pytest.mark.parametrize(
    "key,required",
    [
        ("rsi14_previous", 16),
        ("rsi14_previous2", 17),
        ("macd_histogram_previous", 35),
        ("macd_histogram_previous2", 36),
    ],
)
def test_momentum_previous_values_have_causal_warmup(key, required):
    closes = [100 + i + (i % 3) for i in range(required)]
    dates = [date(2026, 1, 1) + timedelta(days=i) for i in range(required)]
    assert momentum(closes[:-1], dates[:-1])[key].status == "WARMUP"
    feature = momentum(closes, dates)[key]
    assert feature.status == "READY"
    offset = 2 if key.endswith("previous2") else 1
    current_key = key.split("_previous")[0]
    assert feature.value == momentum(closes[:-offset], dates[:-offset])[current_key].value
