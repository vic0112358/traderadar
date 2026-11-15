"""Add nullable compressed payload column to feature snapshots."""

import sqlalchemy as sa
from alembic import op

revision = "0010_compressed_payloads"
down_revision = "0009_watches"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("feature_snapshots") as batch:
        batch.add_column(sa.Column("payload_z", sa.LargeBinary(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("feature_snapshots") as batch:
        batch.drop_column("payload_z")
