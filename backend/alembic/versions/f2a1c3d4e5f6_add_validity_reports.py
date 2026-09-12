"""add typed validity reports

Revision ID: f2a1c3d4e5f6
Revises: e16d203ab7c4
Create Date: 2026-09-12 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f2a1c3d4e5f6"
down_revision: str | None = "e16d203ab7c4"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("measurement_results") as batch:
        batch.add_column(sa.Column("validity_report", sa.JSON(), nullable=True))
    with op.batch_alter_table("analytical_artifacts") as batch:
        batch.add_column(sa.Column("validity_report", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("analytical_artifacts") as batch:
        batch.drop_column("validity_report")
    with op.batch_alter_table("measurement_results") as batch:
        batch.drop_column("validity_report")
