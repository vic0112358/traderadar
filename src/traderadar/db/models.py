"""Stable security identity with deliberately nonunique current symbols."""

from datetime import datetime
from enum import StrEnum
from zoneinfo import ZoneInfo

from sqlalchemy import CheckConstraint, String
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
