from datetime import date, timedelta

from traderadar.features.contracts import FeatureBar, FeatureConfig
from traderadar.features.entry_timing import entry_timing
from traderadar.features.smc import smc


def bars(closes):
    return [
        FeatureBar(
            session_date=date(2025, 1, 1) + timedelta(days=i),
            open=c - 0.2,
            high=c + 1,
            low=c - 1,
            close=c,
            volume=100,
        )
        for i, c in enumerate(closes)
    ]


def test_first_structure_break_is_unclassified_and_deduplicated():
    rows = bars([10, 11, 15, 11, 10, 17, 14, 17])
    config = FeatureConfig(pivot_left=2, pivot_right=2)
    result = smc(rows, config)
    events = result["smc_break_events"].value
    bullish = [e for e in events if e["direction"] == "BULLISH"]
    assert len(bullish) == 1
    assert bullish[0]["event_type"] == "INITIAL_BREAK"
    assert bullish[0]["known_at"] < bullish[0]["event_session"]
    assert smc(rows[:5], config)["smc_break_events"].value == []


def test_reversal_clock_survives_repeated_touches_and_down_days():
    rows = bars([100] * 20 + [101, 102, 101, 102, 102])
    config = FeatureConfig()
    initial = entry_timing(rows[:21], config, {})["ema20_entry_timing"].value
    later = entry_timing(rows, config, {})["ema20_entry_timing"].value
    assert initial["confirmation_session"] == later["confirmation_session"]
    assert later["confirmation_age"] == 5
    assert later["stage"] == "RECOVERED"
    assert later["reward_risk"] is None


def test_breakout_has_own_clock_and_preserves_it():
    rows = bars([100] * 20 + [103, 104, 105, 104])
    result = entry_timing(rows, FeatureConfig(), {})["breakout20_entry_timing"].value
    assert result["confirmation_session"] == rows[20].session_date.isoformat()
    assert result["confirmation_age"] == 3


def test_prefix_replay_and_correction():
    rows = bars([100] * 20 + [101, 102, 103])
    prefix = entry_timing(rows[:21], FeatureConfig(), {})["ema20_entry_timing"].value
    rows[-1].close = 110
    assert entry_timing(rows[:21], FeatureConfig(), {})["ema20_entry_timing"].value == prefix
    changed = [b.model_copy(deep=True) for b in rows]
    changed[19].open = 101
    changed[20].open = 102
    assert (
        entry_timing(changed, FeatureConfig(), {})["ema20_entry_timing"].value[
            "confirmation_session"
        ]
        != prefix["confirmation_session"]
    )


def test_latest_filter_replays_full_segment_and_gap_resets_clocks():
    from traderadar.features.engine import compute_series
    from traderadar.market.calendar import NYSECalendar

    rows = bars([100] * 20 + [101, 102, 103])
    dates = NYSECalendar().sessions(date(2025, 1, 2), date(2025, 3, 1))
    for row, day in zip(rows, dates):
        row.session_date = day
    config = FeatureConfig()
    full = compute_series(rows, config)
    filtered = compute_series(rows, config, output_dates={rows[-1].session_date})
    assert filtered[-1].values["ema20_entry_timing"] == full[-1].values["ema20_entry_timing"]
    removed = rows[:20] + rows[21:]
    reset = compute_series(removed, config, output_dates={removed[-1].session_date})[-1]
    assert reset.values["ema20_entry_timing"].value is None
    assert reset.values["smc_break_events"].value == []


def test_weekly_smc_is_independent_and_omits_emas():
    from traderadar.features.engine import compute_series

    rows = bars([10, 11, 15, 11, 10, 17, 14, 17])
    for i, row in enumerate(rows):
        row.session_date = date(2025, 1, 3) + timedelta(weeks=i)
        row.week_start = row.session_date - timedelta(days=4)
        row.week_end = row.session_date
        row.timeframe = "1w"
    config = FeatureConfig(timeframe="1w", pivot_left=2, pivot_right=2)
    result = compute_series(rows, config, output_dates={rows[-1].session_date})[-1]
    assert not any(k.startswith("ema") for k in result.values)
    assert result.values["smc_latest_break"].value["event_type"] == "INITIAL_BREAK"


def test_equal_levels_use_atr_and_later_confirmation():
    rows = bars([100] * 15 + [95, 100, 95.05, 100])
    result = smc(rows, FeatureConfig(pivot_left=1, pivot_right=1))
    group = next(g for g in result["smc_equal_levels"].value if g["event_type"] == "EQL")
    assert len(group["pivot_ids"]) == 2
    assert group["known_at"] == rows[18].session_date.isoformat()
    assert not smc(rows[:18], FeatureConfig(pivot_left=1, pivot_right=1))["smc_equal_levels"].value


def test_sweep_reclaim_invalidates_and_keeps_first_clock():
    rows = bars([100] * 15 + [99, 95, 99, 99, 94, 93])
    result = smc(rows, FeatureConfig(pivot_left=1, pivot_right=1))
    event = next(
        e
        for e in result["smc_sweep_events"].value
        if e["origin_session"] == rows[16].session_date.isoformat()
    )
    assert event["event_session"] == rows[19].session_date.isoformat()
    assert event["known_at"] == rows[17].session_date.isoformat()
    assert event["invalidated"]
    assert event["invalidation_session"] == rows[20].session_date.isoformat()
    assert event["age"] == 1


def test_distinct_advance_then_new_touch_rearms_without_early_clock_reset():
    rows = bars([100] * 20 + [110, 111, 112, 106, 104])
    config = FeatureConfig()
    before_touch = entry_timing(rows[:-1], config, {})["ema20_entry_timing"].value
    after_touch = entry_timing(rows, config, {})["ema20_entry_timing"].value
    assert before_touch["confirmation_session"] == rows[19].session_date.isoformat()
    assert after_touch["touch_session"] == rows[24].session_date.isoformat()
    assert after_touch["confirmation_session"] == rows[24].session_date.isoformat()
    assert after_touch["confirmation_age"] == 0


def test_distinct_breakout_after_advance_has_new_clock():
    rows = bars([100] * 20 + [103, 110, 111, 112, 114])
    config = FeatureConfig()
    result = entry_timing(rows, config, {})["breakout20_entry_timing"].value
    assert result["confirmation_session"] == rows[-1].session_date.isoformat()


def test_historical_target_is_frozen_even_after_candidate_expiry():
    rows = bars([100] * 45)
    rows[5].high = 110
    config = FeatureConfig(candidate_age=20)
    before = entry_timing(rows[:20], config, {})["ema20_entry_timing"].value
    after = entry_timing(rows, config, {})["ema20_entry_timing"].value
    assert before["target_price"] == after["target_price"] == 110
    assert before["target_known_at"] == after["target_known_at"]
