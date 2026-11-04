"""Trial registration and append-only transitions."""

from typing import Any

from sqlalchemy import JSON, CheckConstraint, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from traderadar.db.models import Base


class ValidationTrial(Base):
    __tablename__ = "validation_trials"
    __table_args__ = (
        UniqueConstraint("trial_id", "event_hash"),
        CheckConstraint("phase IN ('REGISTERED', 'COMPLETED', 'ABORTED')"),
        Index(
            "uq_validation_registration",
            "trial_id",
            unique=True,
            sqlite_where=text("phase = 'REGISTERED'"),
            postgresql_where=text("phase = 'REGISTERED'"),
        ),
    )
    event_id: Mapped[int] = mapped_column(primary_key=True)
    trial_id: Mapped[str] = mapped_column(String, index=True)
    registered_at: Mapped[str] = mapped_column(String)
    parent_registration_event_id: Mapped[int | None] = mapped_column(
        ForeignKey("validation_trials.event_id")
    )
    phase: Mapped[str] = mapped_column(String)
    spec_hash: Mapped[str] = mapped_column(String)
    event_hash: Mapped[str] = mapped_column(String)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON)
