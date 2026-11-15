"""Immutable feature observations and timezone-aware retrieval."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from traderadar.db.models import FeatureObservation
from traderadar.features.payload_codec import decode_payload, encode_payload


def payload_of(row: FeatureObservation) -> dict[str, Any]:
    """Decode the compressed payload when present, else the legacy JSON column."""
    if row.payload_z is not None:
        return decode_payload(row.payload_z)
    return row.payload


def observations(
    session: Session, security_id: int, provider: str, timeframe: str
) -> list[FeatureObservation]:
    return list(
        session.scalars(
            select(FeatureObservation).where(
                FeatureObservation.security_id == security_id,
                FeatureObservation.provider == provider,
                FeatureObservation.timeframe == timeframe,
            )
        )
    )


def latest(
    session: Session, security_id: int, provider: str, timeframe: str
) -> FeatureObservation | None:
    rows = observations(session, security_id, provider, timeframe)
    return max(
        rows,
        key=lambda row: (row.session_date, datetime.fromisoformat(row.computed_at), row.id),
        default=None,
    )


def materialized_dates(
    session: Session, security_id: int, provider: str, timeframe: str
) -> set[date]:
    return {row.session_date for row in observations(session, security_id, provider, timeframe)}


def save(
    session: Session,
    *,
    security_id: int,
    provider: str,
    timeframe: str,
    session_date: date,
    version: str,
    config_fingerprint: str,
    input_fingerprint: str,
    computed_at: str,
    payload: dict[str, Any],
) -> bool:
    existing = session.scalar(
        select(FeatureObservation.id).where(
            FeatureObservation.security_id == security_id,
            FeatureObservation.provider == provider,
            FeatureObservation.timeframe == timeframe,
            FeatureObservation.session_date == session_date,
            FeatureObservation.version == version,
            FeatureObservation.config_fingerprint == config_fingerprint,
            FeatureObservation.input_fingerprint == input_fingerprint,
        )
    )
    if existing is not None:
        return False
    session.add(
        FeatureObservation(
            security_id=security_id,
            provider=provider,
            timeframe=timeframe,
            session_date=session_date,
            version=version,
            config_fingerprint=config_fingerprint,
            input_fingerprint=input_fingerprint,
            computed_at=computed_at,
            payload=None,
            payload_z=encode_payload(payload),
        )
    )
    session.flush()
    return True


def matching(
    session: Session,
    security_id: int,
    provider: str,
    timeframe: str,
    session_date: date,
    config_fingerprint: str,
    input_fingerprint: str,
) -> FeatureObservation | None:
    """Reuse an audited result even when a correction later returns to old values."""
    return session.scalar(
        select(FeatureObservation).where(
            FeatureObservation.security_id == security_id,
            FeatureObservation.provider == provider,
            FeatureObservation.timeframe == timeframe,
            FeatureObservation.session_date == session_date,
            FeatureObservation.config_fingerprint == config_fingerprint,
            FeatureObservation.input_fingerprint == input_fingerprint,
        )
    )
