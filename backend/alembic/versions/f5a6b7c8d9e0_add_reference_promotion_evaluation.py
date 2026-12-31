"""add reference promotion evaluation artifacts

Revision ID: f5a6b7c8d9e0
Revises: e4f5a6b7c8d9
Create Date: 2026-09-27 19:45:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f5a6b7c8d9e0"
down_revision: str | None = "e4f5a6b7c8d9"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "reference_promotion_manifests",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("annotation_set_id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("evaluation_version", sa.String(length=40), nullable=False),
        sa.Column("split_policy_ids", sa.JSON(), nullable=False),
        sa.Column("development_population_hash", sa.String(length=64), nullable=False),
        sa.Column("heldout_population_hash", sa.String(length=64), nullable=False),
        sa.Column("producer_identity", sa.JSON(), nullable=False),
        sa.Column("producer_hash", sa.String(length=64), nullable=False),
        sa.Column("codebook_identity", sa.JSON(), nullable=False),
        sa.Column("comparison_protocol", sa.JSON(), nullable=False),
        sa.Column("uncertainty_procedure", sa.JSON(), nullable=False),
        sa.Column("trained_annotator_baseline", sa.JSON(), nullable=False),
        sa.Column("reference_independence", sa.JSON(), nullable=False),
        sa.Column("operating_policy", sa.JSON(), nullable=False),
        sa.Column("retrieval_evidence", sa.JSON(), nullable=True),
        sa.Column("manifest_hash", sa.String(length=64), nullable=False),
        sa.Column("frozen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["annotation_set_id"], ["annotation_sets.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in (
        "annotation_set_id",
        "analysis_run_id",
        "development_population_hash",
        "heldout_population_hash",
        "producer_hash",
    ):
        op.create_index(
            op.f(f"ix_reference_promotion_manifests_{column}"),
            "reference_promotion_manifests",
            [column],
        )
    op.create_index(
        op.f("ix_reference_promotion_manifests_manifest_hash"),
        "reference_promotion_manifests",
        ["manifest_hash"],
        unique=True,
    )

    op.create_table(
        "reference_promotion_results",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("manifest_id", sa.String(length=36), nullable=False),
        sa.Column("report", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["manifest_id"], ["reference_promotion_manifests.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("manifest_id"),
    )
    op.create_index(
        op.f("ix_reference_promotion_results_manifest_id"),
        "reference_promotion_results",
        ["manifest_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_reference_promotion_results_content_hash"),
        "reference_promotion_results",
        ["content_hash"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("reference_promotion_results")
    op.drop_table("reference_promotion_manifests")
