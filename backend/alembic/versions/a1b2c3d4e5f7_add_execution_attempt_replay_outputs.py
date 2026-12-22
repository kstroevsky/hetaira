"""add execution attempt replay output provenance columns

Revision ID: a1b2c3d4e5f7
Revises: f1a2b3c4d5e6
Create Date: 2026-12-21 17:45:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a1b2c3d4e5f7"
down_revision: str | None = "f1a2b3c4d5e6"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("analysis_execution_attempts") as batch:
        batch.add_column(
            sa.Column("logical_specification_hash", sa.String(length=64), nullable=True)
        )
        batch.add_column(
            sa.Column("output_content_hash", sa.String(length=64), nullable=True)
        )
        batch.add_column(
            sa.Column("output_object_path", sa.String(length=255), nullable=True)
        )
        batch.add_column(sa.Column("replay_comparison", sa.JSON(), nullable=True))
        batch.create_index(
            op.f("ix_analysis_execution_attempts_logical_specification_hash"),
            ["logical_specification_hash"],
            unique=False,
        )
        batch.create_index(
            op.f("ix_analysis_execution_attempts_output_content_hash"),
            ["output_content_hash"],
            unique=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("analysis_execution_attempts") as batch:
        batch.drop_index(op.f("ix_analysis_execution_attempts_output_content_hash"))
        batch.drop_index(op.f("ix_analysis_execution_attempts_logical_specification_hash"))
        batch.drop_column("replay_comparison")
        batch.drop_column("output_object_path")
        batch.drop_column("output_content_hash")
        batch.drop_column("logical_specification_hash")
