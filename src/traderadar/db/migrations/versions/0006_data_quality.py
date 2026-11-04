"""Add immutable market source evidence and nullable legacy links."""

import sqlalchemy as sa
from alembic import op

revision = "0006_data_quality"
down_revision = "0005_strategy_observations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "market_data_receipts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("request_fingerprint", sa.String(), nullable=False),
        sa.Column("attempt_id", sa.String(), nullable=False),
        sa.Column("security_id", sa.Integer(), sa.ForeignKey("securities.id"), nullable=True),
        sa.Column("symbol_requested", sa.String(), nullable=False),
        sa.Column("symbol_alias", sa.String(), nullable=False),
        sa.Column("stage", sa.String(), nullable=False),
        sa.Column("requested_start", sa.Date(), nullable=False),
        sa.Column("requested_end", sa.Date(), nullable=False),
        sa.Column("received_at", sa.String(), nullable=False),
        sa.Column("source_as_of", sa.String(), nullable=True),
        sa.Column("representation", sa.String(), nullable=False),
        sa.Column("artifact_relative_path", sa.String(), nullable=False),
        sa.Column("content_sha256", sa.String(), nullable=False),
        sa.Column("adapter_version", sa.String(), nullable=False),
        sa.Column("library_version", sa.String(), nullable=False),
        sa.Column("parameters_json", sa.JSON(), nullable=False),
        sa.UniqueConstraint("attempt_id", "symbol_requested", "content_sha256", "representation"),
    )
    op.create_table(
        "market_data_quality_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "receipt_id", sa.Integer(), sa.ForeignKey("market_data_receipts.id"), nullable=False
        ),
        sa.Column("security_id", sa.Integer(), sa.ForeignKey("securities.id"), nullable=True),
        sa.Column("session_date", sa.Date(), nullable=True),
        sa.Column("rule_version", sa.String(), nullable=False),
        sa.Column("classification", sa.String(), nullable=False),
        sa.Column("severity", sa.String(), nullable=False),
        sa.Column("raw_row_json", sa.JSON(), nullable=False),
        sa.Column("diagnostics_json", sa.JSON(), nullable=False),
        sa.Column("observed_at", sa.String(), nullable=False),
        sa.Column("event_fingerprint", sa.String(), nullable=False),
        sa.UniqueConstraint("receipt_id", "event_fingerprint"),
    )
    for table in ("daily_prices", "refresh_log"):
        with op.batch_alter_table(
            table,
            table_args=(
                (sa.CheckConstraint("stage IN ('recent', 'deep')", name="ck_refresh_log_stage"),)
                if table == "refresh_log"
                else ()
            ),
        ) as batch:
            batch.add_column(sa.Column("receipt_id", sa.Integer(), nullable=True))
            batch.create_foreign_key(
                f"fk_{table}_receipt", "market_data_receipts", ["receipt_id"], ["id"]
            )
    op.add_column(
        "universe_membership_events", sa.Column("observed_attributes", sa.JSON(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("universe_membership_events", "observed_attributes")
    for table in ("daily_prices", "refresh_log"):
        with op.batch_alter_table(
            table,
            table_args=(
                (sa.CheckConstraint("stage IN ('recent', 'deep')", name="ck_refresh_log_stage"),)
                if table == "refresh_log"
                else ()
            ),
        ) as batch:
            batch.drop_constraint(f"fk_{table}_receipt", type_="foreignkey")
            batch.drop_column("receipt_id")
    op.drop_table("market_data_quality_events")
    op.drop_table("market_data_receipts")
