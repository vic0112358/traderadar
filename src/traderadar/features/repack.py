"""Resumable conversion of legacy JSON snapshot payloads to compressed form."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from traderadar.db.models import FeatureObservation
from traderadar.features.payload_codec import encode_payload


def repack_payloads(
    session_factory: Callable[[], AbstractContextManager[Session]],
    *,
    batch: int = 2000,
    dry_run: bool = False,
    after_batch: Callable[[int], None] | None = None,
) -> dict[str, int]:
    """Fill ``payload_z`` from ``payload`` for rows that lack it.

    Rows are selected by ``payload_z IS NULL``; ``payload`` is left unchanged.
    Each batch is committed on its own, so a re-run resumes from the rows that
    still lack ``payload_z``. Rows whose legacy payload is JSON null have
    nothing to encode and are counted as skipped.
    """
    if batch < 1:
        raise ValueError("batch must be at least 1")
    pending = FeatureObservation.payload_z.is_(None)
    if dry_run:
        with session_factory() as session:
            remaining = session.scalar(
                select(func.count()).select_from(FeatureObservation).where(pending)
            )
        return {"encoded": 0, "skipped": 0, "remaining": int(remaining or 0)}

    encoded = skipped = 0
    last_id = 0
    while True:
        with session_factory() as session:
            rows = list(
                session.scalars(
                    select(FeatureObservation)
                    .where(pending, FeatureObservation.id > last_id)
                    .order_by(FeatureObservation.id)
                    .limit(batch)
                )
            )
            if not rows:
                break
            batch_encoded = 0
            for row in rows:
                if row.payload is None:
                    skipped += 1
                    continue
                row.payload_z = encode_payload(row.payload)
                batch_encoded += 1
            last_id = rows[-1].id
        encoded += batch_encoded  # the session above committed on exit
        if after_batch is not None:
            after_batch(batch_encoded)
    return {"encoded": encoded, "skipped": skipped, "remaining": skipped}
