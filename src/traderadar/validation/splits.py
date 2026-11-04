"""Chronological purge/embargo and train-only normalization primitives."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from math import sqrt

from traderadar.validation.contracts import Fold


@dataclass(frozen=True)
class Interval:
    identity: int
    entry: date
    end: date


def chronological_split(
    rows: Sequence[Interval], fold: Fold, sessions: Sequence[date], embargo_sessions: int = 20
) -> tuple[list[int], list[int]]:
    if embargo_sessions < 20:
        raise ValueError("At least 20-session embargo required")
    previous = [d for d in sessions if d < fold.test_start]
    embargo_start = previous[-embargo_sessions] if len(previous) >= embargo_sessions else date.min
    train = [
        r.identity
        for r in rows
        if fold.train_start <= r.entry <= fold.train_end and r.end < embargo_start
    ]
    test = [r.identity for r in rows if fold.test_start <= r.entry <= fold.test_end]
    return train, test


def fit_normalization(train: Sequence[float]) -> tuple[float, float]:
    if not train:
        raise ValueError("Training values required")
    center = sum(train) / len(train)
    scale = sqrt(sum((x - center) ** 2 for x in train) / len(train))
    return center, scale or 1.0


def normalize(values: Sequence[float], fitted: tuple[float, float]) -> list[float]:
    center, scale = fitted
    return [(x - center) / scale for x in values]
