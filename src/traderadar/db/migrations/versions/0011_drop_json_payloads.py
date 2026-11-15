"""Drop the uncompressed JSON payload column from feature snapshots."""

import logging

import sqlalchemy as sa
from alembic import op

log = logging.getLogger("alembic.runtime.migration")

revision = "0011_drop_json_payloads"
down_revision = "0010_compressed_payloads"
branch_labels = None
depends_on = None

# Unnamed CHECK constraints are not carried over by SQLite batch recreation.
_TABLE_ARGS = (sa.CheckConstraint("timeframe IN ('1d', '1w')"),)


def upgrade() -> None:
    missing = op.get_bind().scalar(
        sa.text("SELECT COUNT(*) FROM feature_snapshots WHERE payload_z IS NULL")
    )
    if missing:
        raise RuntimeError(
            f"Cannot drop feature_snapshots.payload: {missing} feature snapshot row(s) "
            "have no compressed payload_z; run `traderadar features repack` first"
        )
    # The table rebuild drops the referenced parent, which would orphan these links.
    # Each observation keeps its own daily/weekly snapshot copies in its payload.
    bind = op.get_bind()
    cleared = bind.execute(
        sa.text(
            "UPDATE strategy_observations SET daily_feature_id = NULL, weekly_feature_id = NULL"
            " WHERE daily_feature_id IS NOT NULL OR weekly_feature_id IS NOT NULL"
        )
    ).rowcount
    log.info("Cleared feature snapshot links on %d strategy observation(s)", cleared)
    with op.batch_alter_table("feature_snapshots", table_args=_TABLE_ARGS) as batch:
        batch.drop_column("payload")
    orphans = bind.execute(sa.text("PRAGMA foreign_key_check")).fetchall()
    if orphans:
        raise RuntimeError(
            f"Foreign key check failed after dropping payload: {len(orphans)} row(s)"
        )


def downgrade() -> None:
    # Data is not reconstructed: the column returns empty and nullable.
    with op.batch_alter_table("feature_snapshots", table_args=_TABLE_ARGS) as batch:
        batch.add_column(sa.Column("payload", sa.JSON(), nullable=True))
