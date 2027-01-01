"""add anti barnum challenge packets

Revision ID: e5f6a7b8c9d2
Revises: d1e2f3a4b5c6
Create Date: 2026-12-31 16:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e5f6a7b8c9d2"
down_revision: str | None = "d1e2f3a4b5c6"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "claim_challenge_packets",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("claim_table", sa.String(64), nullable=False),
        sa.Column("claim_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=True),
        sa.Column("support", sa.JSON(), nullable=False),
        sa.Column("contradict", sa.JSON(), nullable=False),
        sa.Column("competing", sa.JSON(), nullable=False),
        sa.Column("barnum_specificity", sa.Float(), nullable=True),
        sa.Column("split_half", sa.JSON(), nullable=True),
        sa.Column("base_rate", sa.JSON(), nullable=True),
        sa.Column("forcing_required", sa.Boolean(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("claim_table", "claim_id", name="uq_ccp_claim"),
    )
    op.create_index(
        "ix_ccp_corpus_snap",
        "claim_challenge_packets",
        ["corpus_id", "snapshot_id", "claim_table", "claim_id"],
    )

    op.create_table(
        "claim_challenge_reviews",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("packet_id", sa.String(36), nullable=False),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("actor", sa.String(120), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["packet_id"], ["claim_challenge_packets.id"], ondelete="CASCADE"),
    )
    op.create_index(
        "ix_ccr_corpus_snap", "claim_challenge_reviews", ["corpus_id", "snapshot_id", "packet_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_ccr_corpus_snap", table_name="claim_challenge_reviews")
    op.drop_table("claim_challenge_reviews")
    op.drop_index("ix_ccp_corpus_snap", table_name="claim_challenge_packets")
    op.drop_table("claim_challenge_packets")
