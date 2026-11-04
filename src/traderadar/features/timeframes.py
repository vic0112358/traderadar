"""Completed exchange-week aggregation from cached daily candles."""

from collections import defaultdict
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import cast

from traderadar.market.calendar import MarketCalendar, NYSECalendar

from .contracts import FeatureBar, FeatureConfig
from .inputs import prepare_inputs


def aggregate_weekly(
    bars: Sequence[FeatureBar],
    *,
    calendar: MarketCalendar | None = None,
    now: datetime | None = None,
) -> list[FeatureBar]:
    calendar = calendar or NYSECalendar()
    latest = calendar.latest_completed_session(now)
    groups: dict[date, list[FeatureBar]] = defaultdict(list)
    for bar in bars:
        groups[bar.session_date - timedelta(days=bar.session_date.weekday())].append(bar)
    result: list[FeatureBar] = []
    for start, source in sorted(groups.items()):
        end = start + timedelta(days=6)
        expected = calendar.sessions(start, end)
        if not expected or expected[-1] > latest:
            continue
        # An incomplete week is omitted; the resulting date gap resets weekly streams.
        if [b.session_date for b in source] != expected:
            continue
        prepared = prepare_inputs(source, FeatureConfig(), calendar)
        price_valid = all(p.price_valid for p in prepared)
        volume_valid = all(p.volume_valid for p in prepared)
        result.append(
            FeatureBar(
                session_date=expected[-1],
                timeframe="1w",
                week_start=start,
                week_end=end,
                open=source[0].open if price_valid else None,
                high=max(cast(float, b.high) for b in source) if price_valid else None,
                low=min(cast(float, b.low) for b in source) if price_valid else None,
                close=source[-1].close if price_valid else None,
                volume=sum(cast(float, b.volume) for b in source) if volume_valid else None,
                provider=source[-1].provider,
                source_days=source,
                splits=next((b.splits for b in source if b.splits not in (0, 1)), 0),
                fetched_at=max(
                    (b.fetched_at for b in source if b.fetched_at is not None), default=None
                ),
            )
        )
    return result
