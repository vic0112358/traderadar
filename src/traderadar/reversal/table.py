"""Materialised reversal signal rows, built from the same logic as the snapshot path."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, date, datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from traderadar.db.models import ReversalSignalRow, serialize_timestamp
from traderadar.reversal.dataset import build_dataset
from traderadar.reversal.signals import SIGNAL_NAMES

BATCH = 1000


def build_table(
    session_factory: Callable[[], AbstractContextManager[Session]],
    *,
    start: date,
    end: date,
    provider: str = "yfinance",
) -> int:
    """Write signal rows for ``start..end``; rows for the same key are replaced."""
    with session_factory() as session:
        rows = build_dataset(session, start=start, end=end, provider=provider)
        stamp = serialize_timestamp(datetime.now(UTC))
        existing = {
            (sid, day): rid
            for rid, sid, day in session.execute(
                select(
                    ReversalSignalRow.id,
                    ReversalSignalRow.security_id,
                    ReversalSignalRow.session_date,
                ).where(
                    ReversalSignalRow.provider == provider,
                    ReversalSignalRow.session_date >= start,
                    ReversalSignalRow.session_date <= end,
                )
            )
        }
        stale = [
            existing[(r.security_id, r.session)]
            for r in rows
            if (r.security_id, r.session) in existing
        ]
        for i in range(0, len(stale), BATCH):
            session.execute(
                delete(ReversalSignalRow).where(ReversalSignalRow.id.in_(stale[i : i + BATCH]))
            )
        for i in range(0, len(rows), BATCH):
            session.add_all(
                ReversalSignalRow(
                    security_id=r.security_id,
                    provider=provider,
                    session_date=r.session,
                    fwd_excess_10=r.fwd_excess_10,
                    fwd_excess_20=r.fwd_excess_20,
                    computed_at=stamp,
                    **{name: r.signals.get(name) for name in SIGNAL_NAMES},
                )
                for r in rows[i : i + BATCH]
            )
            session.flush()
    return len(rows)
