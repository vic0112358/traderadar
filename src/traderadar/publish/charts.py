"""Chart series computed in memory from cached daily bars, one point per bar."""

import calendar
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from traderadar.db.models import FeatureObservation
from traderadar.features.contracts import FeatureBar, FeatureConfig
from traderadar.features.engine import compute_series
from traderadar.features.repository import payload_of
from traderadar.market.calendar import NYSECalendar

ENTRY_TIMING_KEYS = (
    "ema20_entry_timing",
    "ema50_entry_timing",
    "ema100_entry_timing",
    "ema200_entry_timing",
    "breakout20_entry_timing",
)
ENTRY_TIMING_FIELDS = ("reference_price", "invalidation_price", "target_price")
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
    "Levels and S/R": (
        "nearest_support",
        "nearest_resistance",
        "prior_swing_high",
        "pwh",
        "pwl",
        "pmh",
        "pml",
    ),
    "SMC": (),  # markers and lines built from stored events, not scalar series
    "Entry timing": tuple(
        f"{base}_{field}" for base in ENTRY_TIMING_KEYS for field in ENTRY_TIMING_FIELDS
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
ENTRY_TIMING_SERIES = frozenset(SERIES_GROUPS["Entry timing"])
SERIES_KEYS: tuple[str, ...] = tuple(key for keys in SERIES_GROUPS.values() for key in keys)


@dataclass
class ChartSeries:
    dates: list[str] = field(default_factory=list)
    series: dict[str, list[float | None]] = field(default_factory=dict)
    smc_bias: str | None = None
    smc_markers: list[dict[str, Any]] = field(default_factory=list)  # {time, kind, direction}
    smc_lines: list[dict[str, Any]] = field(default_factory=list)  # {kind, start, end, price}


def window_start(end: date, months: int = 6) -> date:
    index = end.year * 12 + (end.month - 1) - months
    year, month = divmod(index, 12)
    month += 1
    day = min(end.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def chart_filename(symbol: str, setup: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", f"{symbol}-{setup}".lower()).strip("-")
    return f"{slug}.html"


def _timing_value(values: dict[str, Any], key: str) -> float | None:
    """Entry-timing series keys are '<feature>_<field>'; read the field of a READY object."""
    for field_name in ENTRY_TIMING_FIELDS:
        if key.endswith("_" + field_name):
            entry = values.get(key[: -len(field_name) - 1])
            if not isinstance(entry, dict) or entry.get("status") != "READY":
                return None
            obj = entry.get("value")
            number = obj.get(field_name) if isinstance(obj, dict) else None
            if isinstance(number, bool) or not isinstance(number, (int, float)):
                return None
            return float(number)
    return None


def _numeric(entry: Any, key: str = "") -> float | None:
    if not isinstance(entry, dict) or entry.get("status") != "READY":
        return None
    value = entry.get("value")
    if key in LEVEL_KEYS and isinstance(value, dict):
        value = value.get("price")  # level features store an object with a price field
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _ready_list(values: dict[str, Any], key: str) -> list[dict[str, Any]]:
    entry = values.get(key)
    if not isinstance(entry, dict) or entry.get("status") != "READY":
        return []
    items = entry.get("value")
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []


def _collect_smc(values: dict[str, Any], result: ChartSeries, seen: set[tuple[Any, ...]]) -> None:
    """Events are cumulative per snapshot: keep each once, on its own event_session bar."""
    dates = set(result.dates)
    first = result.dates[0] if result.dates else ""

    def clip(day: str) -> str:
        return max(day, first)

    for key in ("smc_break_events", "smc_sweep_events"):
        for ev in _ready_list(values, key):
            day = ev.get("event_session")
            kind = "SWEEP" if key == "smc_sweep_events" else ev.get("event_type")
            ident = (key, day, kind, ev.get("direction"), ev.get("level"))
            if day not in dates or ident in seen:
                continue
            seen.add(ident)
            result.smc_markers.append({"time": day, "kind": kind, "direction": ev.get("direction")})
            origin, level = ev.get("origin_session"), ev.get("level")
            if key == "smc_break_events" and origin and isinstance(level, (int, float)):
                result.smc_lines.append(
                    {"kind": "BREAK", "start": clip(origin), "end": day, "price": float(level)}
                )
    for ev in _ready_list(values, "smc_equal_levels"):
        origin = ev.get("origin_session")
        end = ev.get("event_session") or ev.get("known_at")
        price = ev.get("price")
        eq_ident = ("eq", ev.get("source_id"), end)
        if (
            eq_ident in seen
            or end not in dates
            or not origin
            or not isinstance(price, (int, float))
        ):
            continue
        seen.add(eq_ident)
        result.smc_lines.append(
            {
                "kind": ev.get("event_type") or "EQ",
                "start": clip(origin),
                "end": end,
                "price": float(price),
            }
        )


def build_series(snapshots: list[tuple[date, dict[str, Any]]]) -> ChartSeries:
    """Align payloads by day; non-READY or absent values become None gaps."""
    ordered = sorted(snapshots, key=lambda item: item[0])
    result = ChartSeries(
        dates=[day.isoformat() for day, _ in ordered],
        series={key: [] for key in SERIES_KEYS},
    )
    seen: set[tuple[Any, ...]] = set()
    for _, payload in ordered:
        values = payload.get("values") or {}
        bias = values.get(SMC_BIAS_KEY)
        if isinstance(bias, dict) and bias.get("status") == "READY":
            if isinstance(bias.get("value"), str):
                result.smc_bias = bias["value"]  # latest READY label wins
        for key in SERIES_KEYS:
            result.series[key].append(
                _timing_value(values, key)
                if key in ENTRY_TIMING_SERIES
                else _numeric(values.get(key), key)
            )
        _collect_smc(values, result, seen)
    return result


def compute_chart_series(bars: list[FeatureBar], config: FeatureConfig, end: date) -> ChartSeries:
    """Every bar in the window, with indicators computed from the full cached history.

    Saved snapshots are not enough: default feature runs keep only the latest session, so
    a chart drawn from them skips every session on which no run happened.
    """
    start = window_start(end)
    snapshots = compute_series(
        bars,
        config.model_copy(update={"timeframe": "1d"}),
        calendar=NYSECalendar(),
        output_dates={b.session_date for b in bars if start <= b.session_date <= end},
    )
    return build_series([(s.session_date, s.model_dump(mode="json")) for s in snapshots])


def load_chart_series(session: Session, security_id: int, provider: str, end: date) -> ChartSeries:
    """Series from saved snapshots; only for securities that have no cached bars."""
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
        latest[row.session_date] = payload_of(row)
    return build_series(list(latest.items()))
