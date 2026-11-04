"""Add market cache and identity history without changing M1 security identities."""

from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0002_market_data"
down_revision = "0001_securities"
branch_labels = None
depends_on = None

TABLES = (
    "provider_identifiers",
    "symbol_assignments",
    "universe_membership",
    "daily_prices",
    "price_revisions",
    "refresh_log",
    "universe_membership_events",
)


def _identity_columns() -> list[sa.Column[Any]]:
    return [
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("security_id", sa.Integer(), sa.ForeignKey("securities.id"), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "provider_identifiers",
        *_identity_columns(),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("identifier", sa.String(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.UniqueConstraint("provider", "identifier"),
    )
    op.create_table(
        "symbol_assignments",
        *_identity_columns(),
        sa.Column("symbol", sa.String(), nullable=False),
        sa.Column("exchange", sa.String(), nullable=True),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("valid_from", sa.String(), nullable=False),
        sa.Column("valid_to", sa.String(), nullable=True),
        sa.Column("identity_status", sa.String(), nullable=False),
    )
    op.create_table(
        "universe_membership",
        *_identity_columns(),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("name", sa.String(), nullable=True),
        sa.Column("leveraged", sa.Boolean(), nullable=True),
        sa.Column("inverse", sa.Boolean(), nullable=True),
        sa.Column("first_seen_at", sa.String(), nullable=False),
        sa.Column("last_seen_at", sa.String(), nullable=False),
        sa.UniqueConstraint("security_id", "source"),
    )
    op.create_table(
        "daily_prices",
        *_identity_columns(),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("open", sa.Float(), nullable=False),
        sa.Column("high", sa.Float(), nullable=False),
        sa.Column("low", sa.Float(), nullable=False),
        sa.Column("close", sa.Float(), nullable=False),
        sa.Column("volume", sa.BigInteger(), nullable=False),
        sa.Column("adjusted_close", sa.Float(), nullable=True),
        sa.Column("dividends", sa.Float(), nullable=False),
        sa.Column("splits", sa.Float(), nullable=False),
        sa.Column("fetched_at", sa.String(), nullable=False),
        sa.UniqueConstraint("security_id", "date", "provider"),
    )
    op.create_table(
        "price_revisions",
        *_identity_columns(),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("previous_values", sa.JSON(), nullable=False),
        sa.Column("revised_at", sa.String(), nullable=False),
    )
    op.create_table(
        "refresh_log",
        *_identity_columns(),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("requested_start", sa.Date(), nullable=True),
        sa.Column("requested_end", sa.Date(), nullable=True),
        sa.Column("fetched_at", sa.String(), nullable=False),
        sa.Column("error", sa.String(), nullable=True),
        sa.Column("inserted_rows", sa.Integer(), nullable=False),
        sa.Column("updated_rows", sa.Integer(), nullable=False),
        sa.Column("earliest_revised_date", sa.Date(), nullable=True),
    )
    op.create_table(
        "universe_membership_events",
        *_identity_columns(),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("observed_at", sa.String(), nullable=False),
    )
    for name in TABLES:
        op.create_index(f"ix_{name}_security_id", name, ["security_id"], unique=False)


def downgrade() -> None:
    for name in reversed(TABLES):
        op.drop_index(f"ix_{name}_security_id", table_name=name)
        op.drop_table(name)
