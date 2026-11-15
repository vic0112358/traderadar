"""Add the materialised reversal signal table."""

import sqlalchemy as sa
from alembic import op

revision = "0012_reversal_signal_rows"
down_revision = "0011_drop_json_payloads"
branch_labels = None
depends_on = None

SIGNALS = (
    "rsi_reversal",
    "stochrsi_cross",
    "volume_dryup",
    "ema50_hold",
    "pml_hold",
    "resistance_pressure",
    "macd_contraction",
    "selling_exhaustion",
    "higher_low",
    "volatility_contraction",
    "relative_strength",
    "bollinger_reclaim",
)


def upgrade() -> None:
    op.create_table(
        "reversal_signal_rows",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("security_id", sa.Integer(), sa.ForeignKey("securities.id"), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("session_date", sa.Date(), nullable=False),
        *[sa.Column(name, sa.Float(), nullable=True) for name in SIGNALS],
        sa.Column("fwd_excess_10", sa.Float(), nullable=True),
        sa.Column("fwd_excess_20", sa.Float(), nullable=True),
        sa.Column("computed_at", sa.String(), nullable=False),
    )
    op.create_index(
        "ux_reversal_signal_rows_key",
        "reversal_signal_rows",
        ["security_id", "provider", "session_date"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ux_reversal_signal_rows_key", table_name="reversal_signal_rows")
    op.drop_table("reversal_signal_rows")
