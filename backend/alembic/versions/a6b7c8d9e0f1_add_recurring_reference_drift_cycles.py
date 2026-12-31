"""add recurring reference drift cycles

Revision ID: a6b7c8d9e0f1
Revises: f5a6b7c8d9e0
Create Date: 2026-09-27 20:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a6b7c8d9e0f1"
down_revision: str | None = "f5a6b7c8d9e0"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "reference_drift_assignments",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("protocol_id", sa.String(length=36), nullable=False),
        sa.Column("cycle_index", sa.Integer(), nullable=False),
        sa.Column("original_judgment_id", sa.String(length=36), nullable=False),
        sa.Column("repeat_annotation_set_id", sa.String(length=36), nullable=False),
        sa.Column("repeat_unit_id", sa.String(length=36), nullable=False),
        sa.Column("repeated_judgment_id", sa.String(length=36), nullable=False),
        sa.Column("original_annotator_identity", sa.String(length=240), nullable=False),
        sa.Column("scheduled_repeat_after", sa.DateTime(timezone=True), nullable=False),
        sa.Column("scheduled_repeat_before", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["protocol_id"], ["reference_drift_protocols.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["original_judgment_id"], ["gold_task_judgments.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["repeat_annotation_set_id"], ["annotation_sets.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["repeat_unit_id"], ["annotation_units.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["repeated_judgment_id"], ["gold_task_judgments.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "protocol_id",
            "cycle_index",
            "original_judgment_id",
            name="uq_reference_drift_assignment_cycle_original",
        ),
    )
    for column in (
        "protocol_id",
        "cycle_index",
        "original_judgment_id",
        "repeat_annotation_set_id",
        "repeat_unit_id",
        "original_annotator_identity",
        "scheduled_repeat_after",
        "scheduled_repeat_before",
    ):
        op.create_index(
            op.f(f"ix_reference_drift_assignments_{column}"),
            "reference_drift_assignments",
            [column],
        )
    op.create_index(
        op.f("ix_reference_drift_assignments_repeated_judgment_id"),
        "reference_drift_assignments",
        ["repeated_judgment_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_reference_drift_assignments_content_hash"),
        "reference_drift_assignments",
        ["content_hash"],
        unique=True,
    )

    op.add_column("reference_drift_checks", sa.Column("cycle_index", sa.Integer(), nullable=True))
    op.add_column(
        "reference_drift_checks",
        sa.Column("scheduled_repeat_after", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "reference_drift_checks",
        sa.Column("scheduled_repeat_before", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "reference_drift_checks", sa.Column("eligibility_reasons", sa.JSON(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("reference_drift_checks", "eligibility_reasons")
    op.drop_column("reference_drift_checks", "scheduled_repeat_before")
    op.drop_column("reference_drift_checks", "scheduled_repeat_after")
    op.drop_column("reference_drift_checks", "cycle_index")
    op.drop_table("reference_drift_assignments")
