from datetime import date

from traderadar.publish.charts import build_series, chart_filename, window_start


def test_window_is_six_calendar_months():
    assert window_start(date(2026, 11, 3)) == date(2026, 5, 3)


def test_window_clamps_to_month_end():
    assert window_start(date(2026, 8, 31)) == date(2026, 2, 28)


def test_symbol_with_dot_yields_safe_filename():
    assert chart_filename("BRK.B", "CORE_EMA20_PULLBACK") == "brk-b-core-ema20-pullback.html"


def test_warmup_values_become_gaps():
    snapshots = [
        (
            date(2026, 11, 2),
            {
                "values": {
                    "ema200": {"value": 0.0, "status": "WARMUP"},
                    "close": {"value": 10, "status": "READY"},
                }
            },
        ),
        (
            date(2026, 11, 3),
            {
                "values": {
                    "ema200": {"value": 101.5, "status": "READY"},
                    "close": {"value": 11, "status": "READY"},
                }
            },
        ),
    ]
    result = build_series(snapshots)
    assert result.dates == ["2026-11-02", "2026-11-03"]
    assert result.series["ema200"] == [None, 101.5]
    assert result.series["close"] == [10.0, 11.0]
    assert result.series["rsi14"] == [None, None]


def test_level_object_yields_price_and_gap_when_absent():
    from datetime import date

    from traderadar.publish.charts import SERIES_KEYS, build_series

    snaps = [
        (
            date(2026, 11, 2),
            {"values": {"pwh": {"status": "READY", "value": {"price": 123.5, "kind": "x"}}}},
        ),
        (date(2026, 11, 3), {"values": {"pwh": {"status": "MISSING", "value": None}}}),
    ]
    series = build_series(snaps)
    assert series.series["pwh"] == [123.5, None]
    assert "smc_structure_bias" not in SERIES_KEYS


def test_smc_bias_kept_as_text_not_plotted():
    from datetime import date

    from traderadar.publish.charts import build_series

    snaps = [
        (
            date(2026, 11, 2),
            {"values": {"smc_structure_bias": {"status": "READY", "value": "BULLISH"}}},
        ),
        (
            date(2026, 11, 3),
            {"values": {"smc_structure_bias": {"status": "READY", "value": "BEARISH"}}},
        ),
    ]
    series = build_series(snaps)
    assert series.smc_bias == "BEARISH"


def _smc_snaps():
    from datetime import date

    bos = {
        "event_type": "BOS",
        "direction": "BULLISH",
        "level": 50.0,
        "origin_session": "2026-10-30",
        "event_session": "2026-11-02",
    }
    eq = {
        "event_type": "EQH",
        "source_id": "equal_a:b",
        "price": 60.0,
        "origin_session": "2026-10-29",
        "known_at": "2026-11-03",
    }

    def snap(breaks, eqs):
        return {
            "values": {
                "smc_break_events": {"status": "READY", "value": breaks},
                "smc_equal_levels": {"status": "READY", "value": eqs},
            }
        }

    # cumulative: the later snapshots repeat the same events
    return [
        (date(2026, 11, 2), snap([bos], [])),
        (date(2026, 11, 3), snap([bos], [eq])),
        (date(2026, 11, 4), snap([bos], [eq])),
    ]


def test_bos_marker_only_on_its_event_session():
    from traderadar.publish.charts import build_series

    series = build_series(_smc_snaps())
    assert [(m["time"], m["kind"]) for m in series.smc_markers] == [("2026-11-02", "BOS")]


def test_eq_line_runs_from_origin_to_event_session():
    from traderadar.publish.charts import build_series

    series = build_series(_smc_snaps())
    eq = [ln for ln in series.smc_lines if ln["kind"] == "EQH"]
    assert len(eq) == 1
    # origin precedes the window, so it is clipped to the first chart date
    assert eq[0]["start"] == "2026-11-02" and eq[0]["end"] == "2026-11-03"
    assert eq[0]["price"] == 60.0
    brk = [ln for ln in series.smc_lines if ln["kind"] == "BREAK"]
    assert brk[0]["end"] == "2026-11-02" and brk[0]["price"] == 50.0


def test_levels_and_smc_are_separate_groups_both_off_by_default():
    from traderadar.publish.charts import DEFAULT_VISIBLE_GROUPS, SERIES_GROUPS

    assert "Levels and S/R" in SERIES_GROUPS and "SMC" in SERIES_GROUPS
    assert "pwh" in SERIES_GROUPS["Levels and S/R"]
    assert not set(SERIES_GROUPS["SMC"]) & set(SERIES_GROUPS["Levels and S/R"])
    assert "Levels and S/R" not in DEFAULT_VISIBLE_GROUPS
    assert "SMC" not in DEFAULT_VISIBLE_GROUPS


def test_entry_timing_fields_plotted_only_on_ready_dates():
    from datetime import date

    from traderadar.publish.charts import build_series

    obj = {"reference_price": 10.0, "invalidation_price": 9.0, "target_price": 12.0}
    snaps = [
        (date(2026, 11, 2), {"values": {"ema20_entry_timing": {"status": "READY", "value": obj}}}),
        (date(2026, 11, 3), {"values": {"ema20_entry_timing": {"status": "WARMUP", "value": obj}}}),
        (date(2026, 11, 4), {"values": {}}),
    ]
    s = build_series(snaps).series
    assert s["ema20_entry_timing_reference_price"] == [10.0, None, None]
    assert s["ema20_entry_timing_invalidation_price"] == [9.0, None, None]
    assert s["ema20_entry_timing_target_price"] == [12.0, None, None]


def test_entry_timing_is_its_own_group_off_by_default():
    from traderadar.publish.charts import DEFAULT_VISIBLE_GROUPS, SERIES_GROUPS

    timing = set(SERIES_GROUPS["Entry timing"])
    assert timing and not timing & set(SERIES_GROUPS["Levels and S/R"])
    assert "SMC" in SERIES_GROUPS and "Entry timing" not in DEFAULT_VISIBLE_GROUPS
