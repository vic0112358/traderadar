"""Add ingestion stages and eligibility snapshots while retaining market history."""

import sqlalchemy as sa
from alembic import op

revision = "0003_staged_ingestion"
down_revision = "0002_market_data"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # SQLite ADD COLUMN preserves every existing row and its identity.
    op.add_column(
        "refresh_log",
        sa.Column(
            "stage",
            sa.String(),
            sa.CheckConstraint("stage IN ('recent', 'deep')"),
            nullable=False,
            server_default="deep",
        ),
    )
    op.create_table(
        "eligibility_assessments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("security_id", sa.Integer(), sa.ForeignKey("securities.id"), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("expected_session", sa.Date(), nullable=False),
        sa.Column("version", sa.String(), nullable=False),
        sa.Column("fingerprint", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("reasons", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("assessed_at", sa.String(), nullable=False),
        sa.UniqueConstraint("security_id", "provider", "fingerprint"),
        sa.CheckConstraint("status IN ('PASS', 'FAIL', 'UNKNOWN')"),
    )
    op.create_index(
        "ix_eligibility_assessments_security_id", "eligibility_assessments", ["security_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_eligibility_assessments_security_id", table_name="eligibility_assessments")
    op.drop_table("eligibility_assessments")
    op.drop_column("refresh_log", "stage")
