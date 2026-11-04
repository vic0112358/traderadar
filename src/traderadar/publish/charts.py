"""Chart series built from stored feature snapshots (no recomputation)."""

import calendar
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from traderadar.db.models import FeatureObservation

SERIES_GROUPS: dict[str, tuple[str, ...]] = {
    "Price and volume": ("open", "high", "low", "close", "volume"),
    "Trend": ("ema20", "ema50", "ema100", "ema200"),
    "Bollinger": ("bb_upper20", "bb_middle20", "bb_lower20"),
    "Momentum": (
        "rsi14",
        "stochrsi_k",
        "stochrsi_d",
        "macd_line",
        "macd_signal",
        "macd_histogram",
    ),
    "Risk and volume": ("cmf", "rvol20", "rvol30"),
    "Levels and SMC": (
        "nearest_support",
        "nearest_resistance",
        "prior_swing_high",
        "pwh",
        "pwl",
        "pmh",
        "pml",
    ),
    "Entry timing": (
        "ema20_entry_timing",
        "ema50_entry_timing",
        "ema100_entry_timing",
        "ema200_entry_timing",
        "breakout20_entry_timing",
    ),
}
LEVEL_KEYS = (
    "nearest_support",
    "nearest_resistance",
    "prior_swing_high",
    "pwh",
    "pwl",
    "pmh",
    "pml",
)
SMC_BIAS_KEY = "smc_structure_bias"  # text label, shown in the side panel, never plotted
DEFAULT_VISIBLE_GROUPS = ("Trend", "Bollinger", "Momentum")
SERIES_KEYS: tuple[str, ...] = tuple(key for keys in SERIES_GROUPS.values() for key in keys)


@dataclass
class ChartSeries:
    dates: list[str] = field(default_factory=list)
    series: dict[str, list[float | None]] = field(default_factory=dict)
    smc_bias: str | None = None


def window_start(end: date, months: int = 6) -> date:
    index = end.year * 12 + (end.month - 1) - months
    year, month = divmod(index, 12)
    month += 1
    day = min(end.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def chart_filename(symbol: str, setup: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", f"{symbol}-{setup}".lower()).strip("-")
    return f"{slug}.html"


def _numeric(entry: Any, key: str = "") -> float | None:
    if not isinstance(entry, dict) or entry.get("status") != "READY":
        return None
    value = entry.get("value")
    if key in LEVEL_KEYS and isinstance(value, dict):
        value = value.get("price")  # level features store an object with a price field
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def build_series(snapshots: list[tuple[date, dict[str, Any]]]) -> ChartSeries:
    """Align payloads by day; non-READY or absent values become None gaps."""
    ordered = sorted(snapshots, key=lambda item: item[0])
    result = ChartSeries(
        dates=[day.isoformat() for day, _ in ordered],
        series={key: [] for key in SERIES_KEYS},
    )
    for _, payload in ordered:
        values = payload.get("values") or {}
        bias = values.get(SMC_BIAS_KEY)
        if isinstance(bias, dict) and bias.get("status") == "READY":
            if isinstance(bias.get("value"), str):
                result.smc_bias = bias["value"]  # latest READY label wins
        for key in SERIES_KEYS:
            result.series[key].append(_numeric(values.get(key), key))
    return result


def load_chart_series(session: Session, security_id: int, provider: str, end: date) -> ChartSeries:
    rows = session.scalars(
        select(FeatureObservation)
        .where(
            FeatureObservation.security_id == security_id,
            FeatureObservation.provider == provider,
            FeatureObservation.timeframe == "1d",
            FeatureObservation.session_date >= window_start(end),
            FeatureObservation.session_date <= end,
        )
        .order_by(
            FeatureObservation.session_date, FeatureObservation.computed_at, FeatureObservation.id
        )
    )
    latest: dict[date, dict[str, Any]] = {}
    for row in rows:  # later computations of the same day replace earlier ones
        latest[row.session_date] = row.payload
    return build_series(list(latest.items()))
