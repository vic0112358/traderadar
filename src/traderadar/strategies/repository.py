"""Deterministic streams and append-only, dependency-addressed scan evidence."""

import hashlib
import json
from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid5

from sqlalchemy import select
from sqlalchemy.orm import Session

from traderadar.db.models import StrategyCandidate, StrategyObservation, serialize_timestamp

# Public, fixed namespace: never generate a random namespace at startup.
CANDIDATE_NAMESPACE = UUID("89654879-0be9-51d0-b6aa-df70c5110eed")


def fingerprint(payload: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def candidate_id(
    security_id: int, profile: str, setup: str, strategy_version: str, config_fingerprint: str
) -> str:
    name = json.dumps(
        [security_id, profile, setup, strategy_version, config_fingerprint], separators=(",", ":")
    )
    return str(uuid5(CANDIDATE_NAMESPACE, name))


def save(
    session: Session,
    *,
    security_id: int,
    profile: str,
    setup: str,
    strategy_version: str,
    config_fingerprint: str,
    signal_session: date,
    input_fingerprint: str,
    observed_at: datetime,
    state: str,
    payload: dict[str, Any],
    daily_feature_id: int | None = None,
    weekly_feature_id: int | None = None,
    reconstructed: bool = False,
) -> tuple[StrategyObservation, bool]:
    """Return existing evidence on repeated inputs, including correction reverts."""
    identity = candidate_id(security_id, profile, setup, strategy_version, config_fingerprint)
    stamp = serialize_timestamp(observed_at)
    if session.get(StrategyCandidate, identity) is None:
        session.add(
            StrategyCandidate(
                candidate_id=identity,
                security_id=security_id,
                profile=profile,
                setup=setup,
                strategy_version=strategy_version,
                config_fingerprint=config_fingerprint,
                created_at=stamp,
            )
        )
        session.flush()
    existing = session.scalar(
        select(StrategyObservation).where(
            StrategyObservation.candidate_id == identity,
            StrategyObservation.signal_session == signal_session,
            StrategyObservation.input_fingerprint == input_fingerprint,
        )
    )
    if existing is not None:
        return existing, False
    row = StrategyObservation(
        candidate_id=identity,
        signal_session=signal_session,
        daily_feature_id=daily_feature_id,
        weekly_feature_id=weekly_feature_id,
        input_fingerprint=input_fingerprint,
        observed_at=stamp,
        state=state,
        reconstructed=reconstructed,
        payload=payload,
    )
    session.add(row)
    session.flush()
    return row, True


def observations(session: Session, identity: str) -> list[StrategyObservation]:
    rows = list(
        session.scalars(
            select(StrategyObservation).where(StrategyObservation.candidate_id == identity)
        )
    )
    return sorted(
        rows, key=lambda row: (row.signal_session, datetime.fromisoformat(row.observed_at), row.id)
    )


def latest(session: Session, identity: str) -> StrategyObservation | None:
    rows = observations(session, identity)
    return rows[-1] if rows else None
