"""add immutable population manifests

Revision ID: c4d5e6f7a8b9
Revises: b42c8d0e3f51
Create Date: 2026-09-27 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c4d5e6f7a8b9"
down_revision: str | None = "b42c8d0e3f51"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "population_manifests",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("selector", sa.String(length=120), nullable=False),
        sa.Column("selector_version", sa.String(length=80), nullable=False),
        sa.Column("resolved_dependency_runs", sa.JSON(), nullable=False),
        sa.Column("membership_object_hash", sa.String(length=64), nullable=False),
        sa.Column("exclusion_object_hash", sa.String(length=64), nullable=True),
        sa.Column("population_hash", sa.String(length=64), nullable=False),
        sa.Column("population_count", sa.Integer(), nullable=False),
        sa.Column("exclusion_count", sa.Integer(), nullable=False),
        sa.Column("source_lineage", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["snapshot_id"], ["corpus_snapshots.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in (
        "snapshot_id",
        "selector",
        "selector_version",
        "membership_object_hash",
        "exclusion_object_hash",
        "population_hash",
        "status",
        "content_hash",
    ):
        op.create_index(
            op.f(f"ix_population_manifests_{column}"),
            "population_manifests",
            [column],
            unique=column == "content_hash",
        )


def downgrade() -> None:
    op.drop_table("population_manifests")
