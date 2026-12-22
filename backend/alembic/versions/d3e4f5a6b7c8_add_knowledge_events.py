"""add knowledge events

Revision ID: d3e4f5a6b7c8
Revises: c2d3e4f5a6b7
Create Date: 2026-09-27 09:05:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d3e4f5a6b7c8"
down_revision: str | None = "c2d3e4f5a6b7"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "knowledge_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("corpus_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("semantic_identity_run_id", sa.String(length=36), nullable=False),
        sa.Column("segmentation_run_id", sa.String(length=36), nullable=False),
        sa.Column("event_type", sa.String(length=48), nullable=False),
        sa.Column("subject_scope", sa.String(length=24), nullable=False),
        sa.Column("subject_id", sa.String(length=36), nullable=False),
        sa.Column("identity_reference", sa.JSON(), nullable=False),
        sa.Column("actor_id", sa.String(length=36), nullable=True),
        sa.Column("source_participant_id", sa.String(length=36), nullable=True),
        sa.Column("recipient_id", sa.String(length=36), nullable=True),
        sa.Column("source_message_id", sa.String(length=36), nullable=True),
        sa.Column("source_revision_id", sa.String(length=36), nullable=True),
        sa.Column("source_start_codepoint", sa.Integer(), nullable=True),
        sa.Column("source_end_codepoint", sa.Integer(), nullable=True),
        sa.Column("decision_outcome_object_id", sa.String(length=36), nullable=True),
        sa.Column("event_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("exposure_level", sa.String(length=24), nullable=False),
        sa.Column("exposure_basis", sa.JSON(), nullable=False),
        sa.Column("uncertainty", sa.JSON(), nullable=False),
        sa.Column("producer", sa.String(length=160), nullable=False),
        sa.Column("review", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("alternatives", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["semantic_identity_run_id"], ["analysis_runs.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["segmentation_run_id"], ["segmentation_runs.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["participants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["source_participant_id"], ["participants.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["recipient_id"], ["participants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_message_id"], ["messages.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["source_revision_id"], ["message_revisions.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["decision_outcome_object_id"], ["outcome_objects.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in (
        "corpus_id", "snapshot_id", "analysis_run_id", "semantic_identity_run_id",
        "segmentation_run_id", "event_type", "subject_scope", "subject_id", "actor_id",
        "source_participant_id", "recipient_id", "source_message_id", "source_revision_id",
        "decision_outcome_object_id", "event_at", "observed_at", "exposure_level",
    ):
        op.create_index(op.f(f"ix_knowledge_events_{column}"), "knowledge_events", [column])
    op.create_index(
        op.f("ix_knowledge_events_content_hash"),
        "knowledge_events",
        ["content_hash"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("knowledge_events")
