"""Stable security identity with deliberately nonunique current symbols."""

from datetime import date, datetime
from enum import StrEnum
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    Float,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, validates


class AssetType(StrEnum):
    STOCK = "STOCK"
    ETF = "ETF"
    UNKNOWN = "UNKNOWN"


class ListingStatus(StrEnum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    UNKNOWN = "UNKNOWN"


def serialize_timestamp(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware")
    return value.astimezone(ZoneInfo("America/New_York")).isoformat()


def timestamp_now() -> str:
    return serialize_timestamp(datetime.now(ZoneInfo("America/New_York")))


class Base(DeclarativeBase):
    pass


class Security(Base):
    __tablename__ = "securities"
    __table_args__ = (
        CheckConstraint("length(trim(symbol)) > 0"),
        CheckConstraint("asset_type IN ('STOCK', 'ETF', 'UNKNOWN')"),
        CheckConstraint("listing_status IN ('ACTIVE', 'INACTIVE', 'UNKNOWN')"),
        {"sqlite_autoincrement": True},
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String, index=True)
    exchange: Mapped[str | None] = mapped_column(String, nullable=True)
    asset_type: Mapped[str] = mapped_column(String, default=AssetType.UNKNOWN.value)
    listing_status: Mapped[str] = mapped_column(String, default=ListingStatus.UNKNOWN.value)
    created_at: Mapped[str] = mapped_column(String, default=timestamp_now)
    updated_at: Mapped[str] = mapped_column(String, default=timestamp_now, onupdate=timestamp_now)

    @validates("symbol")
    def validate_symbol(self, _key: str, value: str) -> str:
        normalized = value.strip().upper()
        if not normalized:
            raise ValueError("Symbol must not be blank")
        return normalized

    @validates("created_at", "updated_at")
    def validate_timestamp(self, _key: str, value: str) -> str:
        return serialize_timestamp(datetime.fromisoformat(value))


class ProviderIdentifier(Base):
    __tablename__ = "provider_identifiers"
    __table_args__ = (UniqueConstraint("provider", "identifier"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id"), index=True)
    provider: Mapped[str] = mapped_column(String)
    identifier: Mapped[str] = mapped_column(String)
    created_at: Mapped[str] = mapped_column(String, default=timestamp_now)


class SymbolAssignment(Base):
    __tablename__ = "symbol_assignments"
    id: Mapped[int] = mapped_column(primary_key=True)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id"), index=True)
    symbol: Mapped[str] = mapped_column(String)
    exchange: Mapped[str | None] = mapped_column(String)
    source: Mapped[str] = mapped_column(String)
    valid_from: Mapped[str] = mapped_column(String)
    valid_to: Mapped[str | None] = mapped_column(String)
    identity_status: Mapped[str] = mapped_column(String, default="UNVERIFIED")


class UniverseMembership(Base):
    __tablename__ = "universe_membership"
    __table_args__ = (UniqueConstraint("security_id", "source"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id"), index=True)
    source: Mapped[str] = mapped_column(String)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    name: Mapped[str | None] = mapped_column(String)
    leveraged: Mapped[bool | None] = mapped_column(Boolean)
    inverse: Mapped[bool | None] = mapped_column(Boolean)
    first_seen_at: Mapped[str] = mapped_column(String)
    last_seen_at: Mapped[str] = mapped_column(String)


class DailyPrice(Base):
    __tablename__ = "daily_prices"
    __table_args__ = (UniqueConstraint("security_id", "date", "provider"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id"), index=True)
    date: Mapped[date] = mapped_column(Date)
    provider: Mapped[str] = mapped_column(String)
    open: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    volume: Mapped[int] = mapped_column(BigInteger)
    adjusted_close: Mapped[float | None] = mapped_column(Float)
    dividends: Mapped[float] = mapped_column(Float, default=0.0)
    splits: Mapped[float] = mapped_column(Float, default=0.0)
    fetched_at: Mapped[str] = mapped_column(String)


class PriceRevision(Base):
    __tablename__ = "price_revisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id"), index=True)
    date: Mapped[date] = mapped_column(Date)
    provider: Mapped[str] = mapped_column(String)
    previous_values: Mapped[dict[str, Any]] = mapped_column(JSON)
    revised_at: Mapped[str] = mapped_column(String)


class RefreshLog(Base):
    __tablename__ = "refresh_log"
    __table_args__ = (CheckConstraint("stage IN ('recent', 'deep')"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id"), index=True)
    provider: Mapped[str] = mapped_column(String)
    state: Mapped[str] = mapped_column(String)
    stage: Mapped[str] = mapped_column(String, default="deep", server_default="deep")
    requested_start: Mapped[date | None] = mapped_column(Date)
    requested_end: Mapped[date | None] = mapped_column(Date)
    fetched_at: Mapped[str] = mapped_column(String)
    error: Mapped[str | None] = mapped_column(String)
    inserted_rows: Mapped[int] = mapped_column(default=0)
    updated_rows: Mapped[int] = mapped_column(default=0)
    earliest_revised_date: Mapped[date | None] = mapped_column(Date)


class UniverseMembershipEvent(Base):
    __tablename__ = "universe_membership_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id"), index=True)
    source: Mapped[str] = mapped_column(String)
    active: Mapped[bool] = mapped_column(Boolean)
    observed_at: Mapped[str] = mapped_column(String)


class EligibilityAssessment(Base):
    """Immutable basic-eligibility snapshots, deduplicated by inputs and rules."""

    __tablename__ = "eligibility_assessments"
    __table_args__ = (
        UniqueConstraint("security_id", "provider", "fingerprint"),
        CheckConstraint("status IN ('PASS', 'FAIL', 'UNKNOWN')"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id"), index=True)
    provider: Mapped[str] = mapped_column(String)
    expected_session: Mapped[date] = mapped_column(Date)
    version: Mapped[str] = mapped_column(String)
    fingerprint: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String)
    reasons: Mapped[list[str]] = mapped_column(JSON)
    warnings: Mapped[list[str]] = mapped_column(JSON)
    assessed_at: Mapped[str] = mapped_column(String)

    @validates("assessed_at")
    def validate_timestamp(self, _key: str, value: str) -> str:
        return serialize_timestamp(datetime.fromisoformat(value))


class FeatureObservation(Base):
    """Immutable observations: revised dependencies create a new audit row."""

    __tablename__ = "feature_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "security_id",
            "provider",
            "timeframe",
            "session_date",
            "version",
            "config_fingerprint",
            "input_fingerprint",
        ),
        CheckConstraint("timeframe IN ('1d', '1w')"),
        Index(
            "ix_feature_snapshots_lookup", "security_id", "provider", "timeframe", "session_date"
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id"), index=True)
    provider: Mapped[str] = mapped_column(String)
    timeframe: Mapped[str] = mapped_column(String)
    session_date: Mapped[date] = mapped_column(Date)
    version: Mapped[str] = mapped_column(String)
    config_fingerprint: Mapped[str] = mapped_column(String)
    input_fingerprint: Mapped[str] = mapped_column(String)
    computed_at: Mapped[str] = mapped_column(String, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)

    @validates("computed_at")
    def validate_timestamp(self, _key: str, value: str) -> str:
        return serialize_timestamp(datetime.fromisoformat(value))
