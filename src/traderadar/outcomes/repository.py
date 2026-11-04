"""Dependency-addressed persistence; reversion resolves original evidence."""

from datetime import datetime
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select
from sqlalchemy.orm import Session

from traderadar.db.models import StrategyObservation, serialize_timestamp
from traderadar.outcomes.contracts import Label, OutcomePolicy
from traderadar.outcomes.models import OutcomeObservation, SignalEpisode
from traderadar.strategies.repository import fingerprint

EPISODE_RULE = {
    "version": "episode_v1",
    "fallback": "one_stream_20_sessions",
    "terminal_monitoring_evidence": "unavailable",
}


def resolve_episode(
    session: Session, observation: StrategyObservation, sessions_since_anchor: Any, now: datetime
) -> SignalEpisode:
    rule_hash = fingerprint(EPISODE_RULE)
    episodes = list(
        session.scalars(
            select(SignalEpisode).where(
                SignalEpisode.candidate_id == observation.candidate_id,
                SignalEpisode.episode_policy_hash == rule_hash,
            )
        )
    )
    for episode in sorted(episodes, key=lambda e: e.episode_key, reverse=True):
        anchor = session.get(StrategyObservation, episode.anchor_observation_id)
        assert anchor is not None
        if (
            anchor.signal_session <= observation.signal_session
            and len(sessions_since_anchor(anchor.signal_session, observation.signal_session)) <= 20
        ):
            return episode
    key = observation.signal_session.isoformat()
    episode = SignalEpisode(
        episode_id=str(uuid5(NAMESPACE_URL, observation.candidate_id + rule_hash + key)),
        candidate_id=observation.candidate_id,
        anchor_observation_id=observation.id,
        episode_policy_version="episode_v1",
        episode_policy_hash=rule_hash,
        episode_key=key,
        created_at=serialize_timestamp(now),
        payload_json={**EPISODE_RULE, "anchor_observation_id": observation.id},
    )
    session.add(episode)
    session.flush()
    return episode


def save_label(
    session: Session,
    episode: SignalEpisode,
    observation_id: int,
    label: Label,
    policy: OutcomePolicy,
    manifest: dict[str, Any],
    now: datetime,
) -> tuple[OutcomeObservation, bool]:
    dependency = fingerprint(manifest)
    conditions = (
        OutcomeObservation.episode_id == episode.episode_id,
        OutcomeObservation.strategy_observation_id == observation_id,
        OutcomeObservation.policy_hash == policy.fingerprint,
        OutcomeObservation.horizon == label.horizon,
    )
    old = session.scalar(
        select(OutcomeObservation).where(
            *conditions, OutcomeObservation.input_fingerprint == dependency
        )
    )
    if old:
        return old, False
    previous = session.scalar(
        select(OutcomeObservation).where(*conditions).order_by(OutcomeObservation.id.desc())
    )
    row = OutcomeObservation(
        episode_id=episode.episode_id,
        strategy_observation_id=observation_id,
        policy_version=policy.version,
        policy_hash=policy.fingerprint,
        horizon=label.horizon,
        entry_session=label.entry_session,
        end_session=label.end_session,
        state=label.state,
        input_fingerprint=dependency,
        computed_at=serialize_timestamp(now),
        supersedes_id=previous.id if previous else None,
        payload_json={"manifest": manifest, "metrics": label.metrics},
    )
    session.add(row)
    session.flush()
    return row, True
