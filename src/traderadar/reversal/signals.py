"""Graded reversal signals.

Each signal is a float in [0, 1], or ``None`` when any input it needs is
missing. A missing input is never treated as zero. Price distances are in
units of the ticker's own ATR14. All series are ordered oldest to newest,
the latest session last.
"""

from __future__ import annotations

from dataclasses import dataclass, field

Series = list[float | None]

SIGNAL_NAMES: tuple[str, ...] = (
    "rsi_reversal",
    "stochrsi_cross",
    "volume_dryup",
    "ema50_hold",
    "pml_hold",
    "resistance_pressure",
    "macd_contraction",
    "selling_exhaustion",
    "higher_low",
    "volatility_contraction",
    "relative_strength",
    "bollinger_reclaim",
)

RSI_LEVEL = 40.0
RSI_WINDOW = 10
RSI_SLOPE_SESSIONS = 5
STOCH_RECENCY = 5
STOCH_LEVEL = 40.0
STOCH_DEEP_LEVEL = 20.0
VOLUME_SLOPE_SESSIONS = 5
HOLD_WINDOW = 10
RESISTANCE_WINDOW = 5
MACD_WINDOW = 3
VOL_PERCENTILE_WINDOW = 252
BB_WINDOW = 5


@dataclass(frozen=True)
class SignalSeries:
    """Per-session history for one security, oldest first."""

    open: Series = field(default_factory=list)
    high: Series = field(default_factory=list)
    low: Series = field(default_factory=list)
    close: Series = field(default_factory=list)
    atr14: Series = field(default_factory=list)
    atr_pct: Series = field(default_factory=list)
    rsi14: Series = field(default_factory=list)
    stochrsi_k: Series = field(default_factory=list)
    stochrsi_d: Series = field(default_factory=list)
    rvol20: Series = field(default_factory=list)
    ema50: Series = field(default_factory=list)
    pml: Series = field(default_factory=list)
    macd_histogram: Series = field(default_factory=list)
    nearest_resistance: Series = field(default_factory=list)
    swing_low: Series = field(default_factory=list)
    prior_swing_low: Series = field(default_factory=list)
    bb_lower: Series = field(default_factory=list)
    bb_pct_b: Series = field(default_factory=list)


def _clip(x: float) -> float:
    return max(0.0, min(1.0, x))


def _tail(xs: Series, n: int) -> list[float] | None:
    """Last ``n`` values, or None if short or any value is missing."""
    if len(xs) < n:
        return None
    window = xs[-n:]
    if any(v is None for v in window):
        return None
    return [float(v) for v in window if v is not None]


def _mean(parts: list[float]) -> float:
    return sum(parts) / len(parts)


def rsi_reversal(s: SignalSeries) -> float | None:
    w = _tail(s.rsi14, RSI_WINDOW)
    if w is None:
        return None
    depth = _clip((RSI_LEVEL - min(w)) / 20.0)
    share = sum(1 for v in w if v < RSI_LEVEL) / RSI_WINDOW
    slope = (w[-1] - w[-1 - RSI_SLOPE_SESSIONS]) / RSI_SLOPE_SESSIONS
    rising = _clip(slope / 3.0)
    return _mean([depth, share, rising])


def stochrsi_cross(s: SignalSeries) -> float | None:
    n = STOCH_RECENCY + 1
    k, d = _tail(s.stochrsi_k, n), _tail(s.stochrsi_d, n)
    if k is None or d is None:
        return None
    for age in range(STOCH_RECENCY):  # age 0 = latest session
        i = n - 1 - age
        if k[i - 1] <= d[i - 1] and k[i] > d[i]:
            if k[i] >= STOCH_LEVEL:
                return 0.0
            location = 1.0 if k[i] < STOCH_DEEP_LEVEL else 0.6
            return location * (STOCH_RECENCY - age) / STOCH_RECENCY
    return 0.0


def volume_dryup(s: SignalSeries) -> float | None:
    rv = _tail(s.rvol20, VOLUME_SLOPE_SESSIONS)
    mh = _tail(s.macd_histogram, MACD_WINDOW)
    if rv is None or mh is None:
        return None
    slope = (rv[-1] - rv[0]) / (VOLUME_SLOPE_SESSIONS - 1)
    fading = 1.0 if mh[-1] > mh[0] else 0.0
    return _clip(-slope / 0.1) * fading


def hold_stats(
    close: Series, level: Series, atr: Series
) -> tuple[int, float] | None:
    """Consecutive sessions closed at/above ``level`` (max HOLD_WINDOW) and
    the latest distance above it in ATR units."""
    c, lv, a = (
        _tail(close, HOLD_WINDOW),
        _tail(level, HOLD_WINDOW),
        _tail(atr, HOLD_WINDOW),
    )
    if c is None or lv is None or a is None or a[-1] <= 0:
        return None
    sessions = 0
    for cv, lvv in zip(reversed(c), reversed(lv), strict=True):
        if cv < lvv:
            break
        sessions += 1
    return sessions, (c[-1] - lv[-1]) / a[-1]


def _hold_score(close: Series, level: Series, atr: Series) -> float | None:
    st = hold_stats(close, level, atr)
    if st is None:
        return None
    sessions, dist = st
    if sessions == 0:
        return 0.0
    held = sessions / HOLD_WINDOW
    tight = 1.0 - _clip(dist / 2.0)  # closer to the level = tighter hold
    return _mean([held, tight])


def ema50_hold(s: SignalSeries) -> float | None:
    return _hold_score(s.close, s.ema50, s.atr14)


def pml_hold(s: SignalSeries) -> float | None:
    return _hold_score(s.close, s.pml, s.atr14)


def resistance_pressure(s: SignalSeries) -> float | None:
    c = _tail(s.close, 1)
    r = _tail(s.nearest_resistance, 1)
    a = _tail(s.atr14, 1)
    h = _tail(s.high, RESISTANCE_WINDOW + 1)
    if c is None or r is None or a is None or h is None or a[0] <= 0:
        return None
    proximity = 1.0 - _clip((r[0] - c[0]) / a[0] / 3.0)
    higher = sum(1 for i in range(1, len(h)) if h[i] > h[i - 1])
    return _mean([proximity, higher / RESISTANCE_WINDOW])


def macd_contraction(s: SignalSeries) -> float | None:
    h = _tail(s.macd_histogram, MACD_WINDOW)
    if h is None:
        return None
    if h[0] == 0:
        return 0.0
    return _clip((abs(h[0]) - abs(h[-1])) / abs(h[0]))


def selling_exhaustion(s: SignalSeries) -> float | None:
    o, hi, lo, c, rv = (
        _tail(s.open, 2),
        _tail(s.high, 2),
        _tail(s.low, 2),
        _tail(s.close, 2),
        _tail(s.rvol20, 2),
    )
    if o is None or hi is None or lo is None or c is None or rv is None:
        return None
    if c[0] >= o[0]:
        return 0.0  # prior bar was not a down bar
    volume = _clip(rv[0] - 1.0)
    rng = hi[1] - lo[1]
    position = (c[1] - lo[1]) / rng if rng > 0 else 0.0
    return volume * _clip((position - 0.5) / 0.5)


def higher_low(s: SignalSeries) -> float | None:
    a, p, atr = _tail(s.swing_low, 1), _tail(s.prior_swing_low, 1), _tail(s.atr14, 1)
    if a is None or p is None or atr is None or atr[0] <= 0:
        return None
    return _clip((a[0] - p[0]) / atr[0])


def volatility_contraction(s: SignalSeries) -> float | None:
    w = _tail(s.atr_pct, VOL_PERCENTILE_WINDOW)
    if w is None:
        return None
    below = sum(1 for v in w[:-1] if v < w[-1])
    return 1.0 - below / (len(w) - 1)


def bollinger_reclaim(s: SignalSeries) -> float | None:
    c = _tail(s.close, BB_WINDOW)
    lo = _tail(s.bb_lower, BB_WINDOW)
    pb = _tail(s.bb_pct_b, MACD_WINDOW)
    if c is None or lo is None or pb is None:
        return None
    was_below = any(cv <= lv for cv, lv in zip(c[:-1], lo[:-1], strict=True))
    if not (was_below and c[-1] > lo[-1]):
        return 0.0
    return _clip((pb[-1] - pb[0]) / 0.3)


def compute_signals(series: SignalSeries) -> dict[str, float | None]:
    """All 12 signals in ``SIGNAL_NAMES`` order. Relative strength needs the
    cross-section of the universe, so it is filled elsewhere and is None here."""
    return {
        "rsi_reversal": rsi_reversal(series),
        "stochrsi_cross": stochrsi_cross(series),
        "volume_dryup": volume_dryup(series),
        "ema50_hold": ema50_hold(series),
        "pml_hold": pml_hold(series),
        "resistance_pressure": resistance_pressure(series),
        "macd_contraction": macd_contraction(series),
        "selling_exhaustion": selling_exhaustion(series),
        "higher_low": higher_low(series),
        "volatility_contraction": volatility_contraction(series),
        "relative_strength": None,
        "bollinger_reclaim": bollinger_reclaim(series),
    }
