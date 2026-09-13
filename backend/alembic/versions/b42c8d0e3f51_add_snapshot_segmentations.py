"""add immutable snapshot segmentations

Revision ID: b42c8d0e3f51
Revises: a31b7c9d2e40
Create Date: 2026-09-13 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b42c8d0e3f51"
down_revision: str | None = "a31b7c9d2e40"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "segmentation_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("algorithm", sa.String(length=120), nullable=False),
        sa.Column("configuration", sa.JSON(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("legacy_provenance", sa.String(length=80), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_segmentation_runs_snapshot_id", "segmentation_runs", ["snapshot_id"])
    op.create_index("ix_segmentation_runs_algorithm", "segmentation_runs", ["algorithm"])
    op.create_index(
        "ix_segmentation_runs_fingerprint", "segmentation_runs", ["fingerprint"], unique=True
    )
    op.create_index("ix_segmentation_runs_status", "segmentation_runs", ["status"])
    op.create_table(
        "segmentation_sessions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("segmentation_run_id", sa.String(length=36), nullable=False),
        sa.Column("conversation_id", sa.String(length=36), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"]),
        sa.ForeignKeyConstraint(
            ["segmentation_run_id"], ["segmentation_runs.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "segmentation_run_id",
            "conversation_id",
            "ordinal",
            name="uq_segmentation_session_ordinal",
        ),
    )
    op.create_index(
        "ix_segmentation_sessions_segmentation_run_id",
        "segmentation_sessions",
        ["segmentation_run_id"],
    )
    op.create_index(
        "ix_segmentation_sessions_conversation_id",
        "segmentation_sessions",
        ["conversation_id"],
    )
    op.create_table(
        "segmentation_episodes",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("segmentation_run_id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["segmentation_run_id"], ["segmentation_runs.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["session_id"], ["segmentation_sessions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "segmentation_run_id",
            "session_id",
            "ordinal",
            name="uq_segmentation_episode_ordinal",
        ),
    )
    op.create_index(
        "ix_segmentation_episodes_segmentation_run_id",
        "segmentation_episodes",
        ["segmentation_run_id"],
    )
    op.create_index(
        "ix_segmentation_episodes_session_id", "segmentation_episodes", ["session_id"]
    )
    op.create_table(
        "segmentation_memberships",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("segmentation_run_id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("episode_id", sa.String(length=36), nullable=False),
        sa.Column("message_id", sa.String(length=36), nullable=False),
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["episode_id"], ["segmentation_episodes.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"]),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"]),
        sa.ForeignKeyConstraint(
            ["segmentation_run_id"], ["segmentation_runs.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["session_id"], ["segmentation_sessions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "segmentation_run_id",
            "revision_id",
            name="uq_segmentation_membership_revision",
        ),
        sa.UniqueConstraint(
            "episode_id", "ordinal", name="uq_segmentation_membership_episode_ordinal"
        ),
    )
    for column in (
        "segmentation_run_id",
        "session_id",
        "episode_id",
        "message_id",
        "revision_id",
    ):
        op.create_index(
            f"ix_segmentation_memberships_{column}",
            "segmentation_memberships",
            [column],
        )


def downgrade() -> None:
    op.drop_table("segmentation_memberships")
    op.drop_table("segmentation_episodes")
    op.drop_table("segmentation_sessions")
    op.drop_table("segmentation_runs")
