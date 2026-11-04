"""Paper lifecycle is append-only and separate from manually imported actual fills."""

from typing import Any

from sqlalchemy import JSON, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from traderadar.db.models import Base


class PaperRecord(Base):
    __tablename__ = "paper_records"
    __table_args__ = (UniqueConstraint("kind", "dedupe_key"),)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, index=True)
    recommendation_id: Mapped[str | None] = mapped_column(String, index=True)
    dedupe_key: Mapped[str] = mapped_column(String)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON)


class ActualFillRecord(Base):
    __tablename__ = "actual_option_fills"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    contract_id: Mapped[str] = mapped_column(ForeignKey("option_contracts.id"))
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON)
