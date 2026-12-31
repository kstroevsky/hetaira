"""add the people named for reactions

Revision ID: e3f4a5b6c7d8
Revises: d2e3f4a5b6c7
Create Date: 2026-12-31 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e3f4a5b6c7d8"
down_revision: str | None = "d2e3f4a5b6c7"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "snapshot_message_reactors",
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("message_id", sa.String(36), nullable=False),
        sa.Column("reaction_key", sa.String(240), nullable=False),
        sa.Column("reactor_external_id", sa.String(240), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=True),
        sa.Column("reacted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source", sa.String(24), nullable=False),
        sa.Column("export_index", sa.Integer(), nullable=True),
        sa.Column("may_be_withdrawn", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint(
            "snapshot_id", "message_id", "reaction_key", "reactor_external_id"
        ),
    )
    for column in ("message_id", "reactor_external_id", "participant_id"):
        op.create_index(
            f"ix_snapshot_message_reactors_{column}", "snapshot_message_reactors", [column]
        )


def downgrade() -> None:
    op.drop_table("snapshot_message_reactors")
