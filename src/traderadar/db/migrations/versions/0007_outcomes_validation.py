"""Add append-only equity outcome and preregistered validation evidence."""

import sqlalchemy as sa
from alembic import op

revision = "0007_outcomes_validation"
down_revision = "0006_data_quality"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "signal_episodes",
        sa.Column("episode_id", sa.String(), primary_key=True),
        sa.Column(
            "candidate_id",
            sa.String(),
            sa.ForeignKey("strategy_candidates.candidate_id"),
            nullable=False,
        ),
        sa.Column(
            "anchor_observation_id",
            sa.Integer(),
            sa.ForeignKey("strategy_observations.id"),
            nullable=False,
        ),
        sa.Column("episode_policy_version", sa.String(), nullable=False),
        sa.Column("episode_policy_hash", sa.String(), nullable=False),
        sa.Column("episode_key", sa.String(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.UniqueConstraint("candidate_id", "episode_policy_hash", "episode_key"),
    )
    op.create_table(
        "outcome_observations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "episode_id", sa.String(), sa.ForeignKey("signal_episodes.episode_id"), nullable=False
        ),
        sa.Column(
            "strategy_observation_id",
            sa.Integer(),
            sa.ForeignKey("strategy_observations.id"),
            nullable=False,
        ),
        sa.Column("policy_version", sa.String(), nullable=False),
        sa.Column("policy_hash", sa.String(), nullable=False),
        sa.Column("horizon", sa.String(), nullable=False),
        sa.Column("entry_session", sa.Date(), nullable=False),
        sa.Column("end_session", sa.Date(), nullable=True),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("input_fingerprint", sa.String(), nullable=False),
        sa.Column("computed_at", sa.String(), nullable=False),
        sa.Column(
            "supersedes_id", sa.Integer(), sa.ForeignKey("outcome_observations.id"), nullable=True
        ),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.UniqueConstraint(
            "episode_id", "strategy_observation_id", "policy_hash", "horizon", "input_fingerprint"
        ),
    )
    op.create_index("ix_outcome_observations_episode_id", "outcome_observations", ["episode_id"])
    op.create_table(
        "validation_trials",
        sa.Column("event_id", sa.Integer(), primary_key=True),
        sa.Column("trial_id", sa.String(), nullable=False),
        sa.Column("registered_at", sa.String(), nullable=False),
        sa.Column(
            "parent_registration_event_id",
            sa.Integer(),
            sa.ForeignKey("validation_trials.event_id"),
            nullable=True,
        ),
        sa.Column("phase", sa.String(), nullable=False),
        sa.Column("spec_hash", sa.String(), nullable=False),
        sa.Column("event_hash", sa.String(), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.UniqueConstraint("trial_id", "event_hash"),
        sa.CheckConstraint("phase IN ('REGISTERED', 'COMPLETED', 'ABORTED')"),
    )
    op.create_index("ix_validation_trials_trial_id", "validation_trials", ["trial_id"])
    op.create_index(
        "uq_validation_registration",
        "validation_trials",
        ["trial_id"],
        unique=True,
        sqlite_where=sa.text("phase = 'REGISTERED'"),
        postgresql_where=sa.text("phase = 'REGISTERED'"),
    )


def downgrade() -> None:
    for table in ("validation_trials", "outcome_observations", "signal_episodes"):
        op.drop_table(table)
