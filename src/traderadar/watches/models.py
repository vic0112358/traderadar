"""Separate additive watch persistence, sharing the application's metadata."""

from typing import Any

from sqlalchemy import JSON, CheckConstraint, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from traderadar.db.models import Base


class Watch(Base):
    __tablename__ = "watches"
    __table_args__ = (
        CheckConstraint(
            "state IN ('WATCHING','DEVELOPING','TECHNICAL_CONFIRMED',"
            "'INVALIDATED','EXPIRED','CLOSED')"
        ),
        Index(
            "uq_watches_active_candidate",
            "candidate_id",
            unique=True,
            sqlite_where=text("state IN ('WATCHING','DEVELOPING','TECHNICAL_CONFIRMED')"),
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("strategy_candidates.candidate_id"))
    original_observation_id: Mapped[int] = mapped_column(ForeignKey("strategy_observations.id"))
    state: Mapped[str] = mapped_column(String)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)


class WatchObservation(Base):
    __tablename__ = "watch_observations"
    __table_args__ = (UniqueConstraint("watch_id", "strategy_observation_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    watch_id: Mapped[int] = mapped_column(ForeignKey("watches.id"))
    strategy_observation_id: Mapped[int] = mapped_column(ForeignKey("strategy_observations.id"))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)


class WatchAlert(Base):
    __tablename__ = "watch_alerts"
    __table_args__ = (
        UniqueConstraint("watch_id", "state"),
        CheckConstraint(
            "state IN ('WATCHING','DEVELOPING','TECHNICAL_CONFIRMED',"
            "'INVALIDATED','EXPIRED','CLOSED')"
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    watch_id: Mapped[int] = mapped_column(ForeignKey("watches.id"))
    state: Mapped[str] = mapped_column(String)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
