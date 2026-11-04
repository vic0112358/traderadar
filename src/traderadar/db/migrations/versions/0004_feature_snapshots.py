"""Add immutable technical feature snapshots without altering cached prices."""

import sqlalchemy as sa
from alembic import op

revision = "0004_feature_snapshots"
down_revision = "0003_staged_ingestion"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "feature_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("security_id", sa.Integer(), sa.ForeignKey("securities.id"), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("timeframe", sa.String(), nullable=False),
        sa.Column("session_date", sa.Date(), nullable=False),
        sa.Column("version", sa.String(), nullable=False),
        sa.Column("config_fingerprint", sa.String(), nullable=False),
        sa.Column("input_fingerprint", sa.String(), nullable=False),
        sa.Column("computed_at", sa.String(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.UniqueConstraint(
            "security_id",
            "provider",
            "timeframe",
            "session_date",
            "version",
            "config_fingerprint",
            "input_fingerprint",
        ),
        sa.CheckConstraint("timeframe IN ('1d', '1w')"),
    )
    op.create_index("ix_feature_snapshots_security_id", "feature_snapshots", ["security_id"])
    op.create_index("ix_feature_snapshots_computed_at", "feature_snapshots", ["computed_at"])
    op.create_index(
        "ix_feature_snapshots_lookup",
        "feature_snapshots",
        ["security_id", "provider", "timeframe", "session_date"],
    )


def downgrade() -> None:
    op.drop_table("feature_snapshots")
