"""Candidate LONG_CALL_TIMING_V4 score; unused for ranking until adopted."""

from __future__ import annotations

from datetime import date
from typing import Any

from traderadar.reversal.dataset import SignalRow
from traderadar.reversal.fit import WeightModel, predict
from traderadar.strategies.config import LongCallConfig


def candidate_score(model: WeightModel, signals: dict[str, float | None]) -> float | None:
    """Raw model prediction; the scan maps it to 0-80 points by rank."""
    row = SignalRow(0, "", date.min, signals, None, None)
    return predict(model, row)


def ranking_key(
    config: LongCallConfig, v3_key: tuple[Any, ...], v4_score: float | None
) -> tuple[Any, ...]:
    if not config.reversal_adopted:
        return v3_key
    return (-(v4_score if v4_score is not None else float("-inf")),) + v3_key
