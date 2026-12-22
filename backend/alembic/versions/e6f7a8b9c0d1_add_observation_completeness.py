"""add observation completeness

Revision ID: e6f7a8b9c0d1
Revises: d5e6f7a8b9c0
Create Date: 2026-09-27 01:40:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e6f7a8b9c0d1"
down_revision: str | None = "d5e6f7a8b9c0"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "observation_windows",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("conversation_id", sa.String(length=36), nullable=False),
        sa.Column("profile_version", sa.String(length=80), nullable=False),
        sa.Column("source_snapshot_id", sa.String(length=36), nullable=True),
        sa.Column("source_import_run_id", sa.String(length=36), nullable=True),
        sa.Column("source_artifact_id", sa.String(length=36), nullable=True),
        sa.Column("observed_start_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("observed_end_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("export_cutoff_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("export_cutoff_status", sa.String(length=24), nullable=False),
        sa.Column("starts_mid_conversation", sa.Boolean(), nullable=True),
        sa.Column("starts_mid_conversation_status", sa.String(length=24), nullable=False),
        sa.Column("end_at_cutoff", sa.Boolean(), nullable=True),
        sa.Column("end_at_cutoff_status", sa.String(length=24), nullable=False),
        sa.Column("censor_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("censor_basis", sa.String(length=64), nullable=False),
        sa.Column("prior_history_status", sa.String(length=32), nullable=False),
        sa.Column("source_lineage", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["source_snapshot_id"], ["corpus_snapshots.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["source_import_run_id"], ["import_runs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["source_artifact_id"], ["source_artifacts.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "conversation_id",
            "profile_version",
            name="uq_observation_window_snapshot_conversation_version",
        ),
    )
    for column in (
        "snapshot_id",
        "conversation_id",
        "profile_version",
        "source_snapshot_id",
        "source_import_run_id",
        "source_artifact_id",
        "content_hash",
    ):
        op.create_index(
            op.f(f"ix_observation_windows_{column}"),
            "observation_windows",
            [column],
            unique=column == "content_hash",
        )

    op.create_table(
        "source_completeness_profiles",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("observation_window_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("conversation_id", sa.String(length=36), nullable=False),
        sa.Column("profile_version", sa.String(length=80), nullable=False),
        sa.Column("missing_reply_targets", sa.JSON(), nullable=False),
        sa.Column("tombstone_evidence", sa.JSON(), nullable=False),
        sa.Column("unknown_senders", sa.JSON(), nullable=False),
        sa.Column("join_leave_event_coverage", sa.JSON(), nullable=False),
        sa.Column("reaction_coverage", sa.JSON(), nullable=False),
        sa.Column("edit_coverage", sa.JSON(), nullable=False),
        sa.Column("timestamp_confidence", sa.JSON(), nullable=False),
        sa.Column("source_warnings", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["observation_window_id"], ["observation_windows.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "conversation_id",
            "profile_version",
            name="uq_source_completeness_snapshot_conversation_version",
        ),
    )
    for column in (
        "observation_window_id",
        "snapshot_id",
        "conversation_id",
        "profile_version",
        "content_hash",
    ):
        op.create_index(
            op.f(f"ix_source_completeness_profiles_{column}"),
            "source_completeness_profiles",
            [column],
            unique=column in {"observation_window_id", "content_hash"},
        )


def downgrade() -> None:
    op.drop_table("source_completeness_profiles")
    op.drop_table("observation_windows")
