"""Resumable conversion of legacy JSON snapshot payloads to compressed form."""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import AbstractContextManager

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from traderadar.features.payload_codec import encode_payload

# Plain SQL on purpose: the legacy ``payload`` column is no longer mapped.
_PENDING = "payload_z IS NULL"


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
    still lack ``payload_z``. Every such row is encoded, including rows whose
    legacy payload is JSON null (which round-trips to None); ``skipped`` is
    kept for a stable return shape and is always 0. Once the legacy column has
    been dropped there is nothing to convert and the result is all zeros.
    """
    if batch < 1:
        raise ValueError("batch must be at least 1")
    with session_factory() as session:
        columns = {
            c["name"] for c in inspect(session.connection()).get_columns("feature_snapshots")
        }
        if "payload" not in columns:
            return {"encoded": 0, "skipped": 0, "remaining": 0}
    if dry_run:
        with session_factory() as session:
            remaining = session.scalar(
                text(f"SELECT COUNT(*) FROM feature_snapshots WHERE {_PENDING}")
            )
        return {"encoded": 0, "skipped": 0, "remaining": int(remaining or 0)}

    encoded = 0
    last_id = 0
    while True:
        with session_factory() as session:
            rows = session.execute(
                text(
                    "SELECT id, payload FROM feature_snapshots"
                    f" WHERE {_PENDING} AND id > :last ORDER BY id LIMIT :n"
                ),
                {"last": last_id, "n": batch},
            ).all()
            if not rows:
                break
            for row_id, raw in rows:
                blob = encode_payload(None if raw is None else json.loads(raw))
                session.execute(
                    text("UPDATE feature_snapshots SET payload_z = :z WHERE id = :id"),
                    {"z": blob, "id": row_id},
                )
            last_id = rows[-1][0]
            batch_encoded = len(rows)
        encoded += batch_encoded  # the session above committed on exit
        if after_batch is not None:
            after_batch(batch_encoded)
    return {"encoded": encoded, "skipped": 0, "remaining": 0}
