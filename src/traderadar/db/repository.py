"""Transaction-neutral identity and market-cache operations."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from math import isfinite
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from traderadar.db.models import (
    DailyPrice,
    EligibilityAssessment,
    PriceRevision,
    ProviderIdentifier,
    RefreshLog,
    Security,
    SymbolAssignment,
    UniverseMembership,
    UniverseMembershipEvent,
    serialize_timestamp,
)


@dataclass
class ListingSummary:
    inserted: int = 0
    updated: int = 0
    deactivated: int = 0
    identity_unverified: int = 0
    removal_skipped: bool = False


@dataclass
class BarSummary:
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    earliest_revised_date: date | None = None


def _value(record: Any, key: str, default: Any = None) -> Any:
    return (
        record.get(key, default) if isinstance(record, Mapping) else getattr(record, key, default)
    )


def _timestamp(value: datetime | str) -> str:
    return serialize_timestamp(
        value if isinstance(value, datetime) else datetime.fromisoformat(value)
    )


def list_securities(session: Session, active_only: bool = True) -> list[Security]:
    query = select(Security)
    if active_only:
        query = query.where(Security.listing_status == "ACTIVE")
    return list(session.scalars(query.order_by(Security.symbol, Security.id)))


def get_security(session: Session, symbol: str, exchange: str | None = None) -> Security | None:
    query = select(Security).where(Security.symbol == symbol.strip().upper())
    if exchange is not None:
        query = query.where(Security.exchange == exchange)
    rows = list(session.scalars(query.where(Security.listing_status == "ACTIVE")))
    return rows[0] if len(rows) == 1 else None


def apply_listings(
    session: Session,
    records: Iterable[Any],
    source: str,
    fetched_at: datetime | str,
    complete: bool = False,
) -> ListingSummary:
    timestamp = _timestamp(fetched_at)
    records = list(records)
    result = ListingSummary()
    previous = list(
        session.scalars(
            select(UniverseMembership).where(
                UniverseMembership.source == source, UniverseMembership.active.is_(True)
            )
        )
    )
    seen: set[int] = set()
    keys: set[tuple[str, str | None]] = set()
    for record in records:
        symbol = str(_value(record, "symbol", "")).strip().upper()
        exchange = _value(record, "exchange")
        key = (symbol, exchange)
        if not symbol or key in keys:
            raise ValueError("Listing symbols must be nonblank and unique per exchange")
        keys.add(key)
        identifier = _value(record, "provider_id", _value(record, "provider_identifier"))
        mapping = (
            session.scalar(
                select(ProviderIdentifier).where(
                    ProviderIdentifier.provider == source,
                    ProviderIdentifier.identifier == str(identifier),
                )
            )
            if identifier
            else None
        )
        security = session.get(Security, mapping.security_id) if mapping else None
        if security is None:
            candidates = list(
                session.scalars(
                    select(Security)
                    .join(UniverseMembership)
                    .where(
                        Security.symbol == symbol,
                        Security.exchange == exchange,
                        UniverseMembership.source == source,
                        UniverseMembership.active.is_(True),
                    )
                )
            )
            # Explicit new identifiers cannot be attached to an already identified security.
            if len(candidates) == 1:
                existing_ids = list(
                    session.scalars(
                        select(ProviderIdentifier).where(
                            ProviderIdentifier.security_id == candidates[0].id,
                            ProviderIdentifier.provider == source,
                        )
                    )
                )
                if not identifier or not existing_ids:
                    security = candidates[0]
        if security is None and not candidates:
            legacy = list(
                session.scalars(
                    select(Security).where(
                        Security.symbol == symbol,
                        Security.exchange == exchange,
                        Security.listing_status.in_(["UNKNOWN", "ACTIVE"]),
                        ~Security.id.in_(select(UniverseMembership.security_id)),
                        ~Security.id.in_(select(ProviderIdentifier.security_id)),
                    )
                )
            )
            if len(legacy) == 1:
                security = legacy[0]
        asset_type = str(_value(record, "asset_type", "UNKNOWN")).upper()
        if asset_type not in {"STOCK", "ETF", "UNKNOWN"}:
            raise ValueError(f"Unsupported asset type: {asset_type}")
        if security is None:
            security = Security(
                symbol=symbol,
                exchange=exchange,
                asset_type=asset_type,
                listing_status="ACTIVE",
                created_at=timestamp,
                updated_at=timestamp,
            )
            session.add(security)
            session.flush()
            result.inserted += 1
        else:
            result.updated += 1
        if identifier and mapping is None:
            session.add(
                ProviderIdentifier(
                    security_id=security.id,
                    provider=source,
                    identifier=str(identifier),
                    created_at=timestamp,
                )
            )
        if not identifier:
            result.identity_unverified += 1
        assignment = session.scalar(
            select(SymbolAssignment).where(
                SymbolAssignment.security_id == security.id,
                SymbolAssignment.source == source,
                SymbolAssignment.valid_to.is_(None),
            )
        )
        if assignment is None or (assignment.symbol, assignment.exchange) != key:
            if assignment:
                assignment.valid_to = timestamp
            session.add(
                SymbolAssignment(
                    security_id=security.id,
                    symbol=symbol,
                    exchange=exchange,
                    source=source,
                    valid_from=timestamp,
                    identity_status="VERIFIED" if identifier else "UNVERIFIED",
                )
            )
        security.symbol, security.exchange = symbol, exchange
        security.asset_type, security.listing_status = asset_type, "ACTIVE"
        security.updated_at = timestamp
        member = session.scalar(
            select(UniverseMembership).where(
                UniverseMembership.security_id == security.id, UniverseMembership.source == source
            )
        )
        if member is None:
            member = UniverseMembership(
                security_id=security.id,
                source=source,
                first_seen_at=timestamp,
                last_seen_at=timestamp,
            )
            session.add(member)
        attributes = {
            "symbol": symbol,
            "exchange": exchange,
            "asset_type": asset_type,
            "name": _value(record, "name"),
            "leveraged": _value(record, "leveraged"),
            "inverse": _value(record, "inverse"),
            "identity_status": "VERIFIED" if identifier else "UNVERIFIED",
            "provider_identifier": str(identifier) if identifier else None,
            "publication_time": None,
        }
        latest_event = session.scalar(
            select(UniverseMembershipEvent)
            .where(
                UniverseMembershipEvent.security_id == security.id,
                UniverseMembershipEvent.source == source,
            )
            .order_by(UniverseMembershipEvent.id.desc())
        )
        if (
            member.active is not True
            or latest_event is None
            or latest_event.observed_attributes != attributes
        ):
            session.add(
                UniverseMembershipEvent(
                    security_id=security.id,
                    source=source,
                    active=True,
                    observed_at=timestamp,
                    observed_attributes=attributes,
                )
            )
        member.active, member.last_seen_at = True, timestamp
        member.name = _value(record, "name")
        member.leveraged, member.inverse = _value(record, "leveraged"), _value(record, "inverse")
        seen.add(security.id)
        session.flush()
    # Empty or sharply truncated snapshots never deactivate the existing universe.
    safe = bool(records) and (not previous or len(seen) >= len(previous) * 0.8)
    result.removal_skipped = complete and not safe
    if complete and safe:
        for member in previous:
            if member.security_id not in seen:
                member.active = False
                session.add(
                    UniverseMembershipEvent(
                        security_id=member.security_id,
                        source=source,
                        active=False,
                        observed_at=timestamp,
                    )
                )
                other = session.scalar(
                    select(UniverseMembership).where(
                        UniverseMembership.security_id == member.security_id,
                        UniverseMembership.source != source,
                        UniverseMembership.active.is_(True),
                    )
                )
                if other is None:
                    security = session.get(Security, member.security_id)
                    assert security is not None
                    security.listing_status, security.updated_at = "INACTIVE", timestamp
                assignment = session.scalar(
                    select(SymbolAssignment).where(
                        SymbolAssignment.security_id == member.security_id,
                        SymbolAssignment.source == source,
                        SymbolAssignment.valid_to.is_(None),
                    )
                )
                if assignment:
                    assignment.valid_to = timestamp
                result.deactivated += 1
    session.flush()
    return result


PRICE_FIELDS = ("open", "high", "low", "close", "volume", "adjusted_close", "dividends", "splits")


def upsert_bars(
    session: Session,
    security_id: int,
    bars: Iterable[Any],
    provider: str,
    fetched_at: datetime | str,
    receipt_id: int | None = None,
) -> BarSummary:
    timestamp, result = _timestamp(fetched_at), BarSummary()
    seen: set[date] = set()
    validated: list[tuple[date, dict[str, Any]]] = []
    for bar in bars:
        day = _value(bar, "session_date", _value(bar, "date"))
        if isinstance(day, str):
            day = date.fromisoformat(day)
        if not isinstance(day, date) or isinstance(day, datetime) or day in seen:
            raise ValueError("Bars require unique session dates")
        seen.add(day)
        values = {
            field: _value(bar, field, 0.0 if field in {"dividends", "splits"} else None)
            for field in PRICE_FIELDS
        }
        for field in ("open", "high", "low", "close", "dividends", "splits"):
            value = values[field]
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not isfinite(value)
                or value < 0
                or (field in {"open", "high", "low", "close"} and value == 0)
            ):
                raise ValueError(f"Invalid {field} in bar")
        if values["adjusted_close"] is not None and (
            isinstance(values["adjusted_close"], bool)
            or not isinstance(values["adjusted_close"], (int, float))
            or not isfinite(values["adjusted_close"])
            or values["adjusted_close"] <= 0
        ):
            raise ValueError("Invalid adjusted_close in bar")
        if (
            isinstance(values["volume"], bool)
            or not isinstance(values["volume"], int)
            or values["volume"] < 0
        ):
            raise ValueError("Invalid volume in bar")
        if values["low"] > min(values["open"], values["close"]) or values["high"] < max(
            values["open"], values["close"], values["low"]
        ):
            raise ValueError("Invalid OHLC range")
        validated.append((day, values))
    for day, values in validated:
        row = session.scalar(
            select(DailyPrice).where(
                DailyPrice.security_id == security_id,
                DailyPrice.date == day,
                DailyPrice.provider == provider,
            )
        )
        if row is None:
            session.add(
                DailyPrice(
                    security_id=security_id,
                    date=day,
                    provider=provider,
                    fetched_at=timestamp,
                    receipt_id=receipt_id,
                    **values,
                )
            )
            result.inserted += 1
        elif any(getattr(row, field) != value for field, value in values.items()):
            session.add(
                PriceRevision(
                    security_id=security_id,
                    date=day,
                    provider=provider,
                    previous_values={
                        **{field: getattr(row, field) for field in PRICE_FIELDS},
                        "receipt_id": row.receipt_id,
                    },
                    revised_at=timestamp,
                )
            )
            for field, value in values.items():
                setattr(row, field, value)
            row.fetched_at = timestamp
            row.receipt_id = receipt_id
            result.updated += 1
            result.earliest_revised_date = min(day, result.earliest_revised_date or day)
        else:
            result.unchanged += 1
    session.flush()
    return result


def get_latest_bar_date(session: Session, security_id: int, provider: str) -> date | None:
    return session.scalar(
        select(func.max(DailyPrice.date)).where(
            DailyPrice.security_id == security_id, DailyPrice.provider == provider
        )
    )


def get_cached_bars(
    session: Session,
    security_id: int,
    provider: str,
    start: date | None = None,
    end: date | None = None,
) -> list[DailyPrice]:
    query = select(DailyPrice).where(
        DailyPrice.security_id == security_id, DailyPrice.provider == provider
    )
    if start:
        query = query.where(DailyPrice.date >= start)
    if end:
        query = query.where(DailyPrice.date <= end)
    return list(session.scalars(query.order_by(DailyPrice.date)))


def log_refresh(
    session: Session,
    security_id: int,
    provider: str,
    state: str,
    fetched_at: datetime | str,
    requested_start: date | None = None,
    requested_end: date | None = None,
    error: str | None = None,
    summary: BarSummary | None = None,
    stage: str = "deep",
    receipt_id: int | None = None,
) -> RefreshLog:
    summary = summary or BarSummary()
    row = RefreshLog(
        security_id=security_id,
        provider=provider,
        state=state,
        stage=stage,
        receipt_id=receipt_id,
        fetched_at=_timestamp(fetched_at),
        requested_start=requested_start,
        requested_end=requested_end,
        error=error,
        inserted_rows=summary.inserted,
        updated_rows=summary.updated,
        earliest_revised_date=summary.earliest_revised_date,
    )
    session.add(row)
    session.flush()
    return row


def get_last_refresh(
    session: Session, security_id: int, provider: str, stage: str | None = None
) -> RefreshLog | None:
    query = select(RefreshLog).where(
        RefreshLog.security_id == security_id, RefreshLog.provider == provider
    )
    if stage is not None:
        query = query.where(RefreshLog.stage == stage)
    return session.scalar(query.order_by(RefreshLog.id.desc()).limit(1))


def get_last_successful_refresh(
    session: Session, security_id: int, provider: str, stage: str | None = None
) -> RefreshLog | None:
    query = select(RefreshLog).where(
        RefreshLog.security_id == security_id,
        RefreshLog.provider == provider,
        RefreshLog.state == "success",
    )
    if stage is not None:
        query = query.where(RefreshLog.stage == stage)
    return session.scalar(query.order_by(RefreshLog.id.desc()).limit(1))


def save_eligibility_assessment(
    session: Session,
    security_id: int,
    provider: str,
    *,
    version: str,
    fingerprint: str,
    status: str,
    reasons: list[str],
    warnings: list[str],
    assessed_at: datetime | str,
    expected_session: date,
) -> EligibilityAssessment:
    """Retain history without rewriting identical input/rule/session snapshots."""
    existing = session.scalar(
        select(EligibilityAssessment).where(
            EligibilityAssessment.security_id == security_id,
            EligibilityAssessment.provider == provider,
            EligibilityAssessment.fingerprint == fingerprint,
        )
    )
    if existing is not None:
        return existing
    row = EligibilityAssessment(
        security_id=security_id,
        provider=provider,
        version=version,
        fingerprint=fingerprint,
        status=status,
        reasons=list(reasons),
        warnings=list(warnings),
        assessed_at=_timestamp(assessed_at),
        expected_session=expected_session,
    )
    session.add(row)
    session.flush()
    return row
