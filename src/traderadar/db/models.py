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
    LargeBinary,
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
    receipt_id: Mapped[int | None] = mapped_column(ForeignKey("market_data_receipts.id"))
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
    receipt_id: Mapped[int | None] = mapped_column(ForeignKey("market_data_receipts.id"))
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
    observed_attributes: Mapped[dict[str, Any] | None] = mapped_column(JSON)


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
    payload_z: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)

    @validates("computed_at")
    def validate_timestamp(self, _key: str, value: str) -> str:
        return serialize_timestamp(datetime.fromisoformat(value))


class StrategyCandidate(Base):
    """Stable assessment stream, independent of a trade or monitoring episode."""

    __tablename__ = "strategy_candidates"
    __table_args__ = (
        UniqueConstraint(
            "security_id", "profile", "setup", "strategy_version", "config_fingerprint"
        ),
        CheckConstraint("profile IN ('CORE', 'TACTICAL')"),
        CheckConstraint(
            "setup IN ('CORE_EMA20_PULLBACK', 'CORE_EMA50_PULLBACK', "
            "'TACTICAL_VOLUME_BREAKOUT', 'TACTICAL_EMA50_FIRST_BOUNCE', "
            "'TACTICAL_EMA100_BOUNCE', 'TACTICAL_EMA200_BOUNCE')"
        ),
    )
    candidate_id: Mapped[str] = mapped_column(String, primary_key=True)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id"), index=True)
    profile: Mapped[str] = mapped_column(String)
    setup: Mapped[str] = mapped_column(String)
    strategy_version: Mapped[str] = mapped_column(String)
    config_fingerprint: Mapped[str] = mapped_column(String)
    created_at: Mapped[str] = mapped_column(String)

    @validates("created_at")
    def validate_timestamp(self, _key: str, value: str) -> str:
        return serialize_timestamp(datetime.fromisoformat(value))


class StrategyObservation(Base):
    """Immutable evidence; referenced source rows cannot be deleted."""

    __tablename__ = "strategy_observations"
    __table_args__ = (
        UniqueConstraint("candidate_id", "signal_session", "input_fingerprint"),
        CheckConstraint(
            "state IN ('NOT_EVALUABLE', 'NO_SETUP', 'DEVELOPING', 'TECHNICAL_CONFIRMATION')"
        ),
        Index("ix_strategy_observations_lookup", "candidate_id", "signal_session"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[str] = mapped_column(
        ForeignKey("strategy_candidates.candidate_id"), index=True
    )
    signal_session: Mapped[date] = mapped_column(Date)
    daily_feature_id: Mapped[int | None] = mapped_column(ForeignKey("feature_snapshots.id"))
    weekly_feature_id: Mapped[int | None] = mapped_column(ForeignKey("feature_snapshots.id"))
    input_fingerprint: Mapped[str] = mapped_column(String)
    observed_at: Mapped[str] = mapped_column(String, index=True)
    state: Mapped[str] = mapped_column(String)
    reconstructed: Mapped[bool] = mapped_column(Boolean)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)

    @validates("observed_at")
    def validate_timestamp(self, _key: str, value: str) -> str:
        return serialize_timestamp(datetime.fromisoformat(value))


class MarketDataReceipt(Base):
    __tablename__ = "market_data_receipts"
    __table_args__ = (
        UniqueConstraint("attempt_id", "symbol_requested", "content_sha256", "representation"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String)
    request_fingerprint: Mapped[str] = mapped_column(String)
    attempt_id: Mapped[str] = mapped_column(String)
    security_id: Mapped[int | None] = mapped_column(ForeignKey("securities.id"))
    symbol_requested: Mapped[str] = mapped_column(String)
    symbol_alias: Mapped[str] = mapped_column(String)
    stage: Mapped[str] = mapped_column(String)
    requested_start: Mapped[date] = mapped_column(Date)
    requested_end: Mapped[date] = mapped_column(Date)
    received_at: Mapped[str] = mapped_column(String)
    source_as_of: Mapped[str | None] = mapped_column(String)
    representation: Mapped[str] = mapped_column(String)
    artifact_relative_path: Mapped[str] = mapped_column(String)
    content_sha256: Mapped[str] = mapped_column(String)
    adapter_version: Mapped[str] = mapped_column(String)
    library_version: Mapped[str] = mapped_column(String)
    parameters_json: Mapped[dict[str, Any]] = mapped_column(JSON)


class MarketDataQualityEvent(Base):
    __tablename__ = "market_data_quality_events"
    __table_args__ = (UniqueConstraint("receipt_id", "event_fingerprint"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_id: Mapped[int] = mapped_column(ForeignKey("market_data_receipts.id"))
    security_id: Mapped[int | None] = mapped_column(ForeignKey("securities.id"))
    session_date: Mapped[date | None] = mapped_column(Date)
    rule_version: Mapped[str] = mapped_column(String)
    classification: Mapped[str] = mapped_column(String)
    severity: Mapped[str] = mapped_column(String)
    raw_row_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    diagnostics_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    observed_at: Mapped[str] = mapped_column(String)
    event_fingerprint: Mapped[str] = mapped_column(String)


class ReversalSignalRow(Base):
    """Materialised reversal signals and forward excess returns, one row per session."""

    __tablename__ = "reversal_signal_rows"
    __table_args__ = (
        Index(
            "ux_reversal_signal_rows_key",
            "security_id",
            "provider",
            "session_date",
            unique=True,
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id"))
    provider: Mapped[str] = mapped_column(String)
    session_date: Mapped[date] = mapped_column(Date)
    rsi_reversal: Mapped[float | None] = mapped_column(Float)
    stochrsi_cross: Mapped[float | None] = mapped_column(Float)
    volume_dryup: Mapped[float | None] = mapped_column(Float)
    ema50_hold: Mapped[float | None] = mapped_column(Float)
    pml_hold: Mapped[float | None] = mapped_column(Float)
    resistance_pressure: Mapped[float | None] = mapped_column(Float)
    macd_contraction: Mapped[float | None] = mapped_column(Float)
    selling_exhaustion: Mapped[float | None] = mapped_column(Float)
    higher_low: Mapped[float | None] = mapped_column(Float)
    volatility_contraction: Mapped[float | None] = mapped_column(Float)
    relative_strength: Mapped[float | None] = mapped_column(Float)
    bollinger_reclaim: Mapped[float | None] = mapped_column(Float)
    fwd_excess_10: Mapped[float | None] = mapped_column(Float)
    fwd_excess_20: Mapped[float | None] = mapped_column(Float)
    computed_at: Mapped[str] = mapped_column(String)
