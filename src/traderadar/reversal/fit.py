"""Chronological split and pure-Python ridge fit for the reversal score.

The target is the cross-sectional percentile rank of the forward excess
return on each date, so the fit is insensitive to market-wide moves.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from math import sqrt

from traderadar.reversal.dataset import SignalRow, _percentile_ranks
from traderadar.reversal.signals import SIGNAL_NAMES
from traderadar.validation.contracts import Fold
from traderadar.validation.splits import Interval, chronological_split


def split_dates(
    dates: list[date], *, train_fraction: float = 0.7, embargo_sessions: int = 20
) -> tuple[Interval, Interval]:
    """Oldest ``train_fraction`` of distinct dates train; test starts after an embargo."""
    sessions = sorted(set(dates))
    n_train = int(len(sessions) * train_fraction)
    test_idx = n_train + embargo_sessions
    if n_train < 1 or test_idx >= len(sessions):
        raise ValueError("Not enough distinct dates for the split and embargo")
    fold = Fold(
        train_start=sessions[0],
        train_end=sessions[n_train - 1],
        test_start=sessions[test_idx],
        test_end=sessions[-1],
    )
    rows = [Interval(i, d, d) for i, d in enumerate(sessions)]
    train_ids, test_ids = chronological_split(rows, fold, sessions, embargo_sessions)
    if not train_ids or not test_ids:
        raise ValueError("Split produced an empty interval")
    return (
        Interval(0, sessions[min(train_ids)], sessions[max(train_ids)]),
        Interval(1, sessions[min(test_ids)], sessions[max(test_ids)]),
    )


@dataclass(frozen=True)
class WeightModel:
    weights: dict[str, float]
    means: dict[str, float]
    scales: dict[str, float]
    intercept: float
    horizon: int
    alpha: float


def _solve(a: list[list[float]], b: list[float]) -> list[float]:
    """Gaussian elimination with partial pivoting."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-12:
            continue
        m[col], m[pivot] = m[pivot], m[col]
        for r in range(col + 1, n):
            factor = m[r][col] / m[col][col]
            if factor:
                for c in range(col, n + 1):
                    m[r][c] -= factor * m[col][c]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        if abs(m[i][i]) < 1e-12:
            continue
        x[i] = (m[i][n] - sum(m[i][j] * x[j] for j in range(i + 1, n))) / m[i][i]
    return x


def _targets(rows: list[SignalRow], horizon: int) -> list[float | None]:
    """Per-date percentile rank of the forward excess return (None if unusable)."""
    by_date: dict[date, dict[int, float]] = defaultdict(dict)
    for i, row in enumerate(rows):
        fwd = row.fwd_excess_20 if horizon == 20 else row.fwd_excess_10
        if fwd is not None and all(row.signals.get(n) is not None for n in SIGNAL_NAMES):
            by_date[row.session][i] = fwd
    out: list[float | None] = [None] * len(rows)
    for values in by_date.values():
        for i, rank in _percentile_ranks(values).items():
            out[i] = rank
    return out


def ridge_fit(rows: list[SignalRow], *, horizon: int, alpha: float = 1.0) -> WeightModel:
    if horizon not in (10, 20):
        raise ValueError("horizon must be 10 or 20")
    targets = _targets(rows, horizon)
    used = [(r, t) for r, t in zip(rows, targets) if t is not None]
    if not used:
        raise ValueError("No complete training rows")
    n = len(used)
    k = len(SIGNAL_NAMES)
    means: dict[str, float] = {}
    scales: dict[str, float] = {}
    for name in SIGNAL_NAMES:
        col = [float(r.signals[name]) for r, _ in used]  # type: ignore[arg-type]
        mean = sum(col) / n
        std = sqrt(sum((v - mean) ** 2 for v in col) / n)
        means[name] = mean
        scales[name] = std if std > 1e-12 else 1.0
    constant = {
        name
        for name in SIGNAL_NAMES
        if sum(
            (float(r.signals[name]) - means[name]) ** 2
            for r, _ in used  # type: ignore[arg-type]
        )
        / n
        <= 1e-24
    }
    x = [
        [
            0.0 if name in constant else (float(r.signals[name]) - means[name]) / scales[name]  # type: ignore[arg-type]
            for name in SIGNAL_NAMES
        ]
        for r, _ in used
    ]
    y_mean = sum(t for _, t in used) / n
    y = [t - y_mean for _, t in used]
    xtx = [[sum(row[i] * row[j] for row in x) for j in range(k)] for i in range(k)]
    for i in range(k):
        xtx[i][i] += alpha
    xty = [sum(row[i] * yi for row, yi in zip(x, y)) for i in range(k)]
    w = _solve(xtx, xty)
    weights = {name: (0.0 if name in constant else w[i]) for i, name in enumerate(SIGNAL_NAMES)}
    return WeightModel(
        weights=weights, means=means, scales=scales, intercept=y_mean, horizon=horizon, alpha=alpha
    )


def predict(model: WeightModel, row: SignalRow) -> float | None:
    total = model.intercept
    for name in SIGNAL_NAMES:
        value = row.signals.get(name)
        if value is None:
            return None
        total += model.weights[name] * (value - model.means[name]) / model.scales[name]
    return total
