"""Durable local opportunity watches and append-only evidence."""

import sqlalchemy as sa
from alembic import op

revision = "0009_watches"
down_revision = "0008_options_paper"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "watches",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "candidate_id",
            sa.String(),
            sa.ForeignKey("strategy_candidates.candidate_id"),
            nullable=False,
        ),
        sa.Column(
            "original_observation_id",
            sa.Integer(),
            sa.ForeignKey("strategy_observations.id"),
            nullable=False,
        ),
        sa.Column("state", sa.String(), nullable=False),
        sa.CheckConstraint(
            "state IN ('WATCHING','DEVELOPING','TECHNICAL_CONFIRMED',"
            "'INVALIDATED','EXPIRED','CLOSED')"
        ),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    op.create_index(
        "uq_watches_active_candidate",
        "watches",
        ["candidate_id"],
        unique=True,
        sqlite_where=sa.text("state IN ('WATCHING','DEVELOPING','TECHNICAL_CONFIRMED')"),
    )
    op.create_table(
        "watch_observations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("watch_id", sa.Integer(), sa.ForeignKey("watches.id"), nullable=False),
        sa.Column(
            "strategy_observation_id",
            sa.Integer(),
            sa.ForeignKey("strategy_observations.id"),
            nullable=False,
        ),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.UniqueConstraint("watch_id", "strategy_observation_id"),
    )
    op.create_table(
        "watch_alerts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("watch_id", sa.Integer(), sa.ForeignKey("watches.id"), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.CheckConstraint(
            "state IN ('WATCHING','DEVELOPING','TECHNICAL_CONFIRMED',"
            "'INVALIDATED','EXPIRED','CLOSED')"
        ),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.UniqueConstraint("watch_id", "state"),
    )


def downgrade() -> None:
    op.drop_table("watch_alerts")
    op.drop_table("watch_observations")
    op.drop_table("watches")
