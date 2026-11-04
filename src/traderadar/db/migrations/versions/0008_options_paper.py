"""Offline exact-option observations and separate append-only paper lifecycle."""

import sqlalchemy as sa
from alembic import op

revision = "0008_options_paper"
down_revision = "0007_outcomes_validation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "option_import_batches",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("payload_hash", sa.String(), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
    )
    op.create_table(
        "option_contracts",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("security_id", sa.Integer(), sa.ForeignKey("securities.id"), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
    )
    op.create_table(
        "option_quotes",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("contract_id", sa.String(), sa.ForeignKey("option_contracts.id"), nullable=False),
        sa.Column(
            "batch_id", sa.String(), sa.ForeignKey("option_import_batches.id"), nullable=False
        ),
        sa.Column("known_at", sa.String(), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
    )
    op.create_index("ix_option_quotes_contract_id", "option_quotes", ["contract_id"])
    op.create_table(
        "option_evidence",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("reference_id", sa.String(), nullable=True),
        sa.Column("payload_json", sa.JSON(), nullable=False),
    )
    op.create_index("ix_option_evidence_kind", "option_evidence", ["kind"])
    op.create_index("ix_option_evidence_reference_id", "option_evidence", ["reference_id"])
    op.create_table(
        "paper_records",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("recommendation_id", sa.String(), nullable=True),
        sa.Column("dedupe_key", sa.String(), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.UniqueConstraint("kind", "dedupe_key"),
    )
    op.create_index("ix_paper_records_kind", "paper_records", ["kind"])
    op.create_index("ix_paper_records_recommendation_id", "paper_records", ["recommendation_id"])
    op.create_table(
        "actual_option_fills",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("contract_id", sa.String(), sa.ForeignKey("option_contracts.id"), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
    )


def downgrade() -> None:
    for name in (
        "actual_option_fills",
        "paper_records",
        "option_evidence",
        "option_quotes",
        "option_contracts",
        "option_import_batches",
    ):
        op.drop_table(name)
