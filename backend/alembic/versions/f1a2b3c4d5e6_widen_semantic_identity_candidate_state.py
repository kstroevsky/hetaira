"""widen semantic_identity_candidates.candidate_state to String(48)

Revision ID: f1a2b3c4d5e6
Revises: e0f1a2b3c4d5
Create Date: 2026-12-21 15:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f1a2b3c4d5e6"
down_revision: str | None = "e0f1a2b3c4d5"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("semantic_identity_candidates") as batch:
        batch.alter_column(
            "candidate_state",
            existing_type=sa.String(length=32),
            type_=sa.String(length=48),
            existing_nullable=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("semantic_identity_candidates") as batch:
        batch.alter_column(
            "candidate_state",
            existing_type=sa.String(length=48),
            type_=sa.String(length=32),
            existing_nullable=False,
        )
