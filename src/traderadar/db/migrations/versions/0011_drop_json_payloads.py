"""Drop the uncompressed JSON payload column from feature snapshots."""

import sqlalchemy as sa
from alembic import op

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
    with op.batch_alter_table("feature_snapshots", table_args=_TABLE_ARGS) as batch:
        batch.drop_column("payload")


def downgrade() -> None:
    # Data is not reconstructed: the column returns empty and nullable.
    with op.batch_alter_table("feature_snapshots", table_args=_TABLE_ARGS) as batch:
        batch.add_column(sa.Column("payload", sa.JSON(), nullable=True))
