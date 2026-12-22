"""add specification family artifacts

Revision ID: f8a9b0c1d2e3
Revises: e7f8a9b0c1d2
Create Date: 2026-09-27 07:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f8a9b0c1d2e3"
down_revision: str | None = "e7f8a9b0c1d2"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "specification_families",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("corpus_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("population_manifest_id", sa.String(length=36), nullable=False),
        sa.Column("source_family_id", sa.String(length=36), nullable=True),
        sa.Column("family_key", sa.String(length=160), nullable=False),
        sa.Column("family_version", sa.String(length=40), nullable=False),
        sa.Column("manifest_role", sa.String(length=32), nullable=False),
        sa.Column("estimand", sa.Text(), nullable=False),
        sa.Column("budget", sa.Integer(), nullable=False),
        sa.Column("dimensions", sa.JSON(), nullable=False),
        sa.Column("members", sa.JSON(), nullable=False),
        sa.Column("selection_policy", sa.JSON(), nullable=False),
        sa.Column("dependence_policy", sa.JSON(), nullable=False),
        sa.Column("negative_control_policy", sa.JSON(), nullable=False),
        sa.Column("population_hash", sa.String(length=64), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["population_manifest_id"], ["population_manifests.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["source_family_id"], ["specification_families.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "population_manifest_id",
            "family_key",
            "family_version",
            "manifest_role",
            name="uq_specification_family_manifest",
        ),
    )
    for column in (
        "corpus_id",
        "snapshot_id",
        "population_manifest_id",
        "source_family_id",
        "family_key",
        "manifest_role",
        "population_hash",
    ):
        op.create_index(
            op.f(f"ix_specification_families_{column}"),
            "specification_families",
            [column],
        )
    op.create_index(
        op.f("ix_specification_families_content_hash"),
        "specification_families",
        ["content_hash"],
        unique=True,
    )

    op.create_table(
        "specification_evaluations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("corpus_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("family_id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("evaluation_version", sa.String(length=40), nullable=False),
        sa.Column("member_results", sa.JSON(), nullable=False),
        sa.Column("summary", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["family_id"], ["specification_families.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["analysis_run_id"], ["analysis_runs.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "family_id",
            "evaluation_version",
            name="uq_specification_evaluation_family_version",
        ),
    )
    for column in ("corpus_id", "snapshot_id", "family_id"):
        op.create_index(
            op.f(f"ix_specification_evaluations_{column}"),
            "specification_evaluations",
            [column],
        )
    op.create_index(
        op.f("ix_specification_evaluations_analysis_run_id"),
        "specification_evaluations",
        ["analysis_run_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_specification_evaluations_content_hash"),
        "specification_evaluations",
        ["content_hash"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("specification_evaluations")
    op.drop_table("specification_families")
