"""add immutable feature set manifests

Revision ID: a31b7c9d2e40
Revises: f2a1c3d4e5f6
Create Date: 2026-09-13 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a31b7c9d2e40"
down_revision: str | None = "f2a1c3d4e5f6"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "feature_set_manifests",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("feature_type", sa.String(length=80), nullable=False),
        sa.Column("producer", sa.String(length=240), nullable=False),
        sa.Column("model_revision", sa.String(length=240), nullable=True),
        sa.Column("producer_hash", sa.String(length=64), nullable=False),
        sa.Column("producer_run_ids", sa.JSON(), nullable=False),
        sa.Column("configuration_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("revision_ids", sa.JSON(), nullable=False),
        sa.Column("missing_revision_ids", sa.JSON(), nullable=False),
        sa.Column("membership_hash", sa.String(length=64), nullable=False),
        sa.Column("coverage_count", sa.Integer(), nullable=False),
        sa.Column("missing_count", sa.Integer(), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("dtype", sa.String(length=40), nullable=False),
        sa.Column("normalization", sa.String(length=80), nullable=False),
        sa.Column("truncation", sa.JSON(), nullable=False),
        sa.Column("language_routing", sa.JSON(), nullable=False),
        sa.Column("fit_population", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in (
        "snapshot_id",
        "run_id",
        "feature_type",
        "producer",
        "model_revision",
        "producer_hash",
        "configuration_hash",
        "status",
        "membership_hash",
        "content_hash",
    ):
        op.create_index(
            op.f(f"ix_feature_set_manifests_{column}"),
            "feature_set_manifests",
            [column],
            unique=column == "content_hash",
        )


def downgrade() -> None:
    op.drop_table("feature_set_manifests")
