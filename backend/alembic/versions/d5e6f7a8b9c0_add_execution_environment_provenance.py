"""add execution environment provenance

Revision ID: d5e6f7a8b9c0
Revises: c4d5e6f7a8b9
Create Date: 2026-09-27 00:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d5e6f7a8b9c0"
down_revision: str | None = "c4d5e6f7a8b9"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "execution_environment_manifests",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("git_commit", sa.String(length=64), nullable=True),
        sa.Column("uncommitted_changes_hash", sa.String(length=64), nullable=True),
        sa.Column("dependency_lock_hash", sa.String(length=64), nullable=True),
        sa.Column("dependency_inventory_hash", sa.String(length=64), nullable=False),
        sa.Column("dependency_inventory", sa.JSON(), nullable=False),
        sa.Column("python_version", sa.String(length=160), nullable=False),
        sa.Column("os", sa.JSON(), nullable=False),
        sa.Column("architecture", sa.String(length=120), nullable=False),
        sa.Column("numeric_backend", sa.JSON(), nullable=False),
        sa.Column("thread_configuration", sa.JSON(), nullable=False),
        sa.Column("hardware", sa.JSON(), nullable=False),
        sa.Column("model_runtime_versions", sa.JSON(), nullable=False),
        sa.Column("deterministic_expected", sa.Boolean(), nullable=False),
        sa.Column("determinism_notes", sa.Text(), nullable=False),
        sa.Column("missing_provenance", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in (
        "git_commit",
        "uncommitted_changes_hash",
        "dependency_lock_hash",
        "dependency_inventory_hash",
        "content_hash",
    ):
        op.create_index(
            op.f(f"ix_execution_environment_manifests_{column}"),
            "execution_environment_manifests",
            [column],
            unique=column == "content_hash",
        )
    op.create_table(
        "analysis_execution_attempts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("environment_manifest_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("environment_policy", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["environment_manifest_id"],
            ["execution_environment_manifests.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["analysis_runs.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "run_id", "attempt_number", name="uq_analysis_execution_attempt"
        ),
    )
    op.create_index(
        op.f("ix_analysis_execution_attempts_run_id"),
        "analysis_execution_attempts",
        ["run_id"],
    )
    op.create_index(
        op.f("ix_analysis_execution_attempts_environment_manifest_id"),
        "analysis_execution_attempts",
        ["environment_manifest_id"],
    )
    op.create_index(
        op.f("ix_analysis_execution_attempts_status"),
        "analysis_execution_attempts",
        ["status"],
    )


def downgrade() -> None:
    op.drop_table("analysis_execution_attempts")
    op.drop_table("execution_environment_manifests")
