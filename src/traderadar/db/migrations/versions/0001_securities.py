"""Create the stable security identity foundation."""

import sqlalchemy as sa
from alembic import op

revision = "0001_securities"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "securities",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("symbol", sa.String(), nullable=False),
        sa.Column("exchange", sa.String(), nullable=True),
        sa.Column("asset_type", sa.String(), nullable=False),
        sa.Column("listing_status", sa.String(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("updated_at", sa.String(), nullable=False),
        sa.CheckConstraint("length(trim(symbol)) > 0"),
        sa.CheckConstraint("asset_type IN ('STOCK', 'ETF', 'UNKNOWN')"),
        sa.CheckConstraint("listing_status IN ('ACTIVE', 'INACTIVE', 'UNKNOWN')"),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_securities_symbol", "securities", ["symbol"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_securities_symbol", table_name="securities")
    op.drop_table("securities")
