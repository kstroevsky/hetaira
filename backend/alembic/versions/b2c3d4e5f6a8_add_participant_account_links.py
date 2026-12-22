"""add participant account links table for reversible same-person annotations

Revision ID: b2c3d4e5f6a8
Revises: a1b2c3d4e5f7
Create Date: 2026-12-22 03:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b2c3d4e5f6a8"
down_revision: str | None = "a1b2c3d4e5f7"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "participant_account_links",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("corpus_id", sa.String(length=36), nullable=False),
        sa.Column("participant_a_id", sa.String(length=36), nullable=False),
        sa.Column("participant_b_id", sa.String(length=36), nullable=False),
        sa.Column("relation_kind", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("actor", sa.String(length=120), nullable=False),
        sa.Column("revoked_reason", sa.Text(), nullable=True),
        sa.Column("revoked_by", sa.String(length=120), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_a_id"], ["participants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_b_id"], ["participants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_participant_account_links_corpus_id"),
        "participant_account_links",
        ["corpus_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_participant_account_links_participant_a_id"),
        "participant_account_links",
        ["participant_a_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_participant_account_links_participant_b_id"),
        "participant_account_links",
        ["participant_b_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_participant_account_links_status"),
        "participant_account_links",
        ["status"],
        unique=False,
    )
    op.create_index(
        "ix_account_link_corpus_pair",
        "participant_account_links",
        ["corpus_id", "participant_a_id", "participant_b_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_account_link_corpus_pair", table_name="participant_account_links")
    op.drop_index(
        op.f("ix_participant_account_links_status"),
        table_name="participant_account_links",
    )
    op.drop_index(
        op.f("ix_participant_account_links_participant_b_id"),
        table_name="participant_account_links",
    )
    op.drop_index(
        op.f("ix_participant_account_links_participant_a_id"),
        table_name="participant_account_links",
    )
    op.drop_index(
        op.f("ix_participant_account_links_corpus_id"),
        table_name="participant_account_links",
    )
    op.drop_table("participant_account_links")
