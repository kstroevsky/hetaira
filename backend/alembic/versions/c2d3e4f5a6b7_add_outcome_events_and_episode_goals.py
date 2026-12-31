"""add outcome events and episode goals

Revision ID: c2d3e4f5a6b7
Revises: b0c1d2e3f4a5
Create Date: 2026-09-27 08:35:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c2d3e4f5a6b7"
down_revision: str | None = "b0c1d2e3f4a5"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "outcome_objects",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("corpus_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("discovery_run_id", sa.String(length=36), nullable=False),
        sa.Column("semantic_identity_run_id", sa.String(length=36), nullable=False),
        sa.Column("segmentation_run_id", sa.String(length=36), nullable=False),
        sa.Column("episode_id", sa.String(length=36), nullable=False),
        sa.Column("object_type", sa.String(length=32), nullable=False),
        sa.Column("source_message_id", sa.String(length=36), nullable=False),
        sa.Column("source_revision_id", sa.String(length=36), nullable=False),
        sa.Column("source_annotation_id", sa.String(length=36), nullable=True),
        sa.Column("source_start_codepoint", sa.Integer(), nullable=False),
        sa.Column("source_end_codepoint", sa.Integer(), nullable=False),
        sa.Column("exact_text", sa.Text(), nullable=False),
        sa.Column("exact_text_hash", sa.String(length=64), nullable=False),
        sa.Column("endpoint", sa.JSON(), nullable=False),
        sa.Column("producer", sa.String(length=160), nullable=False),
        sa.Column("discovery_basis", sa.String(length=48), nullable=False),
        sa.Column("record_status", sa.String(length=32), nullable=False),
        sa.Column("review", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("alternatives", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["discovery_run_id"], ["analysis_runs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["semantic_identity_run_id"], ["analysis_runs.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["segmentation_run_id"], ["segmentation_runs.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["episode_id"], ["segmentation_episodes.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["source_message_id"], ["messages.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["source_revision_id"], ["message_revisions.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["source_annotation_id"], ["annotations.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in (
        "corpus_id",
        "snapshot_id",
        "discovery_run_id",
        "semantic_identity_run_id",
        "segmentation_run_id",
        "episode_id",
        "object_type",
        "source_message_id",
        "source_revision_id",
        "source_annotation_id",
        "exact_text_hash",
        "discovery_basis",
        "record_status",
    ):
        op.create_index(op.f(f"ix_outcome_objects_{column}"), "outcome_objects", [column])
    op.create_index(
        op.f("ix_outcome_objects_content_hash"),
        "outcome_objects",
        ["content_hash"],
        unique=True,
    )

    op.create_table(
        "outcome_participants",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("outcome_object_id", sa.String(length=36), nullable=False),
        sa.Column("participant_id", sa.String(length=36), nullable=False),
        sa.Column("role", sa.String(length=48), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["outcome_object_id"], ["outcome_objects.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["participant_id"], ["participants.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "outcome_object_id",
            "participant_id",
            "role",
            name="uq_outcome_participant_role",
        ),
    )
    for column in ("outcome_object_id", "participant_id", "role"):
        op.create_index(
            op.f(f"ix_outcome_participants_{column}"), "outcome_participants", [column]
        )
    op.create_index(
        op.f("ix_outcome_participants_content_hash"),
        "outcome_participants",
        ["content_hash"],
        unique=True,
    )

    op.create_table(
        "outcome_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("outcome_object_id", sa.String(length=36), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("episode_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("observation_state", sa.String(length=24), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_message_id", sa.String(length=36), nullable=True),
        sa.Column("source_revision_id", sa.String(length=36), nullable=True),
        sa.Column("actor_id", sa.String(length=36), nullable=True),
        sa.Column("endpoint", sa.JSON(), nullable=False),
        sa.Column("producer", sa.String(length=160), nullable=False),
        sa.Column("review", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("alternatives", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["outcome_object_id"], ["outcome_objects.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["episode_id"], ["segmentation_episodes.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["source_message_id"], ["messages.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["source_revision_id"], ["message_revisions.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["participants.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "outcome_object_id", "sequence", name="uq_outcome_event_sequence"
        ),
    )
    for column in (
        "outcome_object_id",
        "episode_id",
        "status",
        "observation_state",
        "occurred_at",
        "observed_at",
        "source_message_id",
        "source_revision_id",
        "actor_id",
    ):
        op.create_index(op.f(f"ix_outcome_events_{column}"), "outcome_events", [column])
    op.create_index(
        op.f("ix_outcome_events_content_hash"),
        "outcome_events",
        ["content_hash"],
        unique=True,
    )

    op.create_table(
        "episode_goals",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("corpus_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("segmentation_run_id", sa.String(length=36), nullable=False),
        sa.Column("episode_id", sa.String(length=36), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("goal", sa.String(length=48), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("basis", sa.String(length=32), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("producer", sa.String(length=160), nullable=False),
        sa.Column("review", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("alternatives", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["segmentation_run_id"], ["segmentation_runs.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["episode_id"], ["segmentation_episodes.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("episode_id", "sequence", name="uq_episode_goal_sequence"),
    )
    for column in (
        "corpus_id",
        "snapshot_id",
        "segmentation_run_id",
        "episode_id",
        "goal",
        "action",
        "basis",
        "occurred_at",
        "observed_at",
    ):
        op.create_index(op.f(f"ix_episode_goals_{column}"), "episode_goals", [column])
    op.create_index(
        op.f("ix_episode_goals_content_hash"),
        "episode_goals",
        ["content_hash"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("episode_goals")
    op.drop_table("outcome_events")
    op.drop_table("outcome_participants")
    op.drop_table("outcome_objects")
