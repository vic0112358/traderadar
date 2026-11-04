"""Append-only domain payloads with indexed immutable identities."""

from typing import Any

from sqlalchemy import JSON, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from traderadar.db.models import Base


class OptionImportBatch(Base):
    __tablename__ = "option_import_batches"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    payload_hash: Mapped[str] = mapped_column(String)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON)


class OptionContractRecord(Base):
    __tablename__ = "option_contracts"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id"))
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON)


class OptionQuoteRecord(Base):
    __tablename__ = "option_quotes"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    contract_id: Mapped[str] = mapped_column(ForeignKey("option_contracts.id"), index=True)
    batch_id: Mapped[str] = mapped_column(ForeignKey("option_import_batches.id"))
    known_at: Mapped[str] = mapped_column(String)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON)


class OptionEvidence(Base):
    __tablename__ = "option_evidence"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, index=True)
    reference_id: Mapped[str | None] = mapped_column(String, index=True)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON)
