"""add snapshot_message_observations for reaction history and merged-export provenance

Revision ID: d9e0f1a2b3c4
Revises: c8d9e0f1a2b3
Create Date: 2026-12-20 17:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d9e0f1a2b3c4"
down_revision: str | None = "c8d9e0f1a2b3"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "snapshot_message_observations",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "snapshot_id",
            sa.String(length=36),
            sa.ForeignKey("corpus_snapshots.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "message_id",
            sa.String(length=36),
            sa.ForeignKey("messages.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "revision_id",
            sa.String(length=36),
            sa.ForeignKey("message_revisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("presence_status", sa.String(length=32), nullable=False),
        sa.Column("reactions", sa.JSON(), nullable=False),
        sa.Column("reactions_hash", sa.String(length=64), nullable=False),
        sa.Column("observed_sender_name", sa.String(length=240), nullable=True),
        sa.Column("merge_provenance", sa.JSON(), nullable=False),
        sa.UniqueConstraint(
            "snapshot_id",
            "message_id",
            name="uq_snapshot_message_observation",
        ),
    )
    op.create_index(
        "ix_snapshot_message_observations_snapshot_id",
        "snapshot_message_observations",
        ["snapshot_id"],
    )
    op.create_index(
        "ix_snapshot_message_observations_message_id",
        "snapshot_message_observations",
        ["message_id"],
    )
    op.create_index(
        "ix_snapshot_message_observations_revision_id",
        "snapshot_message_observations",
        ["revision_id"],
    )
    op.create_index(
        "ix_snapshot_message_observations_presence_status",
        "snapshot_message_observations",
        ["presence_status"],
    )
    op.create_index(
        "ix_snapshot_message_observations_reactions_hash",
        "snapshot_message_observations",
        ["reactions_hash"],
    )


def downgrade() -> None:
    op.drop_table("snapshot_message_observations")
