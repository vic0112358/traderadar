"""Append-only derived evidence tables."""

from datetime import date
from typing import Any

from sqlalchemy import JSON, Date, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from traderadar.db.models import Base


class SignalEpisode(Base):
    __tablename__ = "signal_episodes"
    __table_args__ = (UniqueConstraint("candidate_id", "episode_policy_hash", "episode_key"),)
    episode_id: Mapped[str] = mapped_column(String, primary_key=True)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("strategy_candidates.candidate_id"))
    anchor_observation_id: Mapped[int] = mapped_column(ForeignKey("strategy_observations.id"))
    episode_policy_version: Mapped[str] = mapped_column(String)
    episode_policy_hash: Mapped[str] = mapped_column(String)
    episode_key: Mapped[str] = mapped_column(String)
    created_at: Mapped[str] = mapped_column(String)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON)


class OutcomeObservation(Base):
    __tablename__ = "outcome_observations"
    __table_args__ = (
        UniqueConstraint(
            "episode_id", "strategy_observation_id", "policy_hash", "horizon", "input_fingerprint"
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    episode_id: Mapped[str] = mapped_column(ForeignKey("signal_episodes.episode_id"), index=True)
    strategy_observation_id: Mapped[int] = mapped_column(ForeignKey("strategy_observations.id"))
    policy_version: Mapped[str] = mapped_column(String)
    policy_hash: Mapped[str] = mapped_column(String)
    horizon: Mapped[str] = mapped_column(String)
    entry_session: Mapped[date] = mapped_column(Date)
    end_session: Mapped[date | None] = mapped_column(Date)
    state: Mapped[str] = mapped_column(String)
    input_fingerprint: Mapped[str] = mapped_column(String)
    computed_at: Mapped[str] = mapped_column(String)
    supersedes_id: Mapped[int | None] = mapped_column(ForeignKey("outcome_observations.id"))
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON)
