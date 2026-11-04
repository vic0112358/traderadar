"""Add stable strategy streams and immutable assessment evidence."""

import sqlalchemy as sa
from alembic import op

revision = "0005_strategy_observations"
down_revision = "0004_feature_snapshots"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "strategy_candidates",
        sa.Column("candidate_id", sa.String(), primary_key=True),
        sa.Column("security_id", sa.Integer(), sa.ForeignKey("securities.id"), nullable=False),
        sa.Column("profile", sa.String(), nullable=False),
        sa.Column("setup", sa.String(), nullable=False),
        sa.Column("strategy_version", sa.String(), nullable=False),
        sa.Column("config_fingerprint", sa.String(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.UniqueConstraint(
            "security_id", "profile", "setup", "strategy_version", "config_fingerprint"
        ),
        sa.CheckConstraint("profile IN ('CORE', 'TACTICAL')"),
        sa.CheckConstraint(
            "setup IN ('CORE_EMA20_PULLBACK', 'CORE_EMA50_PULLBACK', "
            "'TACTICAL_VOLUME_BREAKOUT', 'TACTICAL_EMA50_FIRST_BOUNCE', "
            "'TACTICAL_EMA100_BOUNCE', 'TACTICAL_EMA200_BOUNCE')"
        ),
    )
    op.create_index("ix_strategy_candidates_security_id", "strategy_candidates", ["security_id"])
    op.create_table(
        "strategy_observations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "candidate_id",
            sa.String(),
            sa.ForeignKey("strategy_candidates.candidate_id"),
            nullable=False,
        ),
        sa.Column("signal_session", sa.Date(), nullable=False),
        sa.Column("daily_feature_id", sa.Integer(), sa.ForeignKey("feature_snapshots.id")),
        sa.Column("weekly_feature_id", sa.Integer(), sa.ForeignKey("feature_snapshots.id")),
        sa.Column("input_fingerprint", sa.String(), nullable=False),
        sa.Column("observed_at", sa.String(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("reconstructed", sa.Boolean(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.UniqueConstraint("candidate_id", "signal_session", "input_fingerprint"),
        sa.CheckConstraint(
            "state IN ('NOT_EVALUABLE', 'NO_SETUP', 'DEVELOPING', 'TECHNICAL_CONFIRMATION')"
        ),
    )
    op.create_index(
        "ix_strategy_observations_candidate_id", "strategy_observations", ["candidate_id"]
    )
    op.create_index(
        "ix_strategy_observations_observed_at", "strategy_observations", ["observed_at"]
    )
    op.create_index(
        "ix_strategy_observations_lookup",
        "strategy_observations",
        ["candidate_id", "signal_session"],
    )


def downgrade() -> None:
    op.drop_table("strategy_observations")
    op.drop_table("strategy_candidates")
