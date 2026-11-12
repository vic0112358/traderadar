from __future__ import annotations

from traderadar.reversal.signals import (
    SIGNAL_NAMES,
    SignalSeries,
    compute_signals,
    hold_stats,
)


def _rsi(values: list[float | None]) -> SignalSeries:
    return SignalSeries(rsi14=values)


def test_signal_names_fixed_order() -> None:
    assert len(SIGNAL_NAMES) == 12
    assert SIGNAL_NAMES[0] == "rsi_reversal"
    assert SIGNAL_NAMES[-1] == "bollinger_reclaim"
    assert compute_signals(SignalSeries())["relative_strength"] is None


def test_missing_inputs_yield_none() -> None:
    hist: list[float | None] = [35.0] * 9 + [None]
    out = compute_signals(_rsi(hist))
    assert out["rsi_reversal"] is None
    assert set(out) == set(SIGNAL_NAMES)
    # nothing else is silently zero when its inputs are absent
    assert all(v is None for v in out.values())


def test_rsi_reversal_rises_with_depth_and_slope() -> None:
    shallow = [39.0] * 4 + [39.0, 39.0, 39.0, 39.0, 39.5, 40.0]
    deep = [25.0] * 4 + [25.0, 26.0, 28.0, 30.0, 33.0, 36.0]
    deep_flat = [25.0] * 10
    s_shallow = compute_signals(_rsi(shallow))["rsi_reversal"]
    s_deep = compute_signals(_rsi(deep))["rsi_reversal"]
    s_flat = compute_signals(_rsi(deep_flat))["rsi_reversal"]
    assert s_deep > s_shallow  # depth direction
    assert s_deep > s_flat  # slope direction
    assert 0.0 <= s_shallow <= s_deep <= 1.0


def _stoch(k: list[float], d: list[float]) -> float | None:
    return compute_signals(SignalSeries(stochrsi_k=k, stochrsi_d=d))[
        "stochrsi_cross"
    ]


def test_stochrsi_cross_needs_cross_below_forty() -> None:
    d = [30.0] * 6
    low = _stoch([10.0, 12.0, 15.0, 20.0, 25.0, 35.0], d)
    high = _stoch([50.0, 52.0, 55.0, 58.0, 60.0, 65.0], [60.0] * 5 + [60.0])
    # cross above 40: %K crosses over %D at 65 > 60 while K >= 40
    assert low is not None and low > 0
    assert high == 0.0
    # more credit below 20 than between 20 and 40
    below20 = _stoch([5.0, 5.0, 5.0, 5.0, 5.0, 15.0], [10.0] * 6)
    between = _stoch([30.0, 30.0, 30.0, 30.0, 30.0, 35.0], [32.0] * 5 + [32.0])
    assert below20 > between
    # more recent cross scores higher
    recent = _stoch([10.0, 10.0, 10.0, 10.0, 10.0, 35.0], [30.0] * 6)
    older = _stoch([10.0, 10.0, 10.0, 35.0, 36.0, 37.0], [30.0] * 6)
    assert recent > older


def test_ema50_hold_counts_sessions_in_atr_units() -> None:
    close = [90.0] * 7 + [101.0, 102.0, 103.0]
    ema = [100.0] * 10
    atr = [2.0] * 10
    sessions, dist = hold_stats(close, ema, atr)
    assert sessions == 3
    assert dist == (103.0 - 100.0) / 2.0
    s = SignalSeries(close=close, ema50=ema, atr14=atr)
    longer = SignalSeries(
        close=[90.0] * 4 + [101.0] * 6, ema50=ema, atr14=atr
    )
    assert compute_signals(longer)["ema50_hold"] > compute_signals(s)["ema50_hold"]
    below = SignalSeries(close=[99.0] * 10, ema50=ema, atr14=atr)
    assert compute_signals(below)["ema50_hold"] == 0.0


def test_volatility_contraction_uses_atr_pct_percentile() -> None:
    base = [float(x) for x in range(1, 253)]
    low = base[1:] + [0.5]  # latest below everything
    high = base[1:] + [999.0]
    mid = base[1:] + [126.5]
    assert len(low) == 252
    f = lambda v: compute_signals(SignalSeries(atr_pct=v))[  # noqa: E731
        "volatility_contraction"
    ]
    assert f(low) == 1.0
    assert f(high) == 0.0
    assert f(high) < f(mid) < f(low)


def test_other_signals_graded() -> None:
    sig = compute_signals(
        SignalSeries(
            close=[10.0, 10.2, 10.4, 10.6, 10.8, 11.0],
            high=[10.1, 10.3, 10.5, 10.7, 10.9, 11.1],
            nearest_resistance=[11.5] * 6,
            atr14=[1.0] * 6,
        )
    )
    near = sig["resistance_pressure"]
    far = compute_signals(
        SignalSeries(
            close=[10.0, 10.2, 10.4, 10.6, 10.8, 11.0],
            high=[10.1, 10.3, 10.5, 10.7, 10.9, 11.1],
            nearest_resistance=[16.0] * 6,
            atr14=[1.0] * 6,
        )
    )["resistance_pressure"]
    assert near > far
    m_fast = compute_signals(SignalSeries(macd_histogram=[-1.0, -0.6, -0.2]))
    m_slow = compute_signals(SignalSeries(macd_histogram=[-1.0, -0.9, -0.8]))
    assert m_fast["macd_contraction"] > m_slow["macd_contraction"]
    hl = compute_signals(
        SignalSeries(swing_low=[9.8], prior_swing_low=[9.0], atr14=[1.0])
    )["higher_low"]
    ll = compute_signals(
        SignalSeries(swing_low=[8.5], prior_swing_low=[9.0], atr14=[1.0])
    )["higher_low"]
    assert hl > ll == 0.0
    ex = compute_signals(
        SignalSeries(
            open=[10.0, 10.0],
            high=[10.2, 10.0],
            low=[9.0, 9.0],
            close=[9.1, 9.9],
            rvol20=[2.0, 1.0],
        )
    )["selling_exhaustion"]
    assert ex is not None and ex > 0
    dry = compute_signals(
        SignalSeries(rvol20=[1.5, 1.3, 1.1, 0.9, 0.7], macd_histogram=[-1, -.6, -.2])
    )["volume_dryup"]
    assert dry is not None and dry > 0
    bb = compute_signals(
        SignalSeries(
            close=[9.0, 9.0, 9.5, 10.0, 10.5],
            bb_lower=[9.5] * 5,
            bb_pct_b=[-0.1, 0.0, 0.1, 0.3, 0.5],
        )
    )["bollinger_reclaim"]
    assert bb is not None and bb > 0
