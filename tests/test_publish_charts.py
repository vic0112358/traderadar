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
