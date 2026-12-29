"""allow one active embedding job per snapshot and model

Revision ID: a7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-12-29 18:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a7b8c9d0e1f2"
down_revision: str | None = "f6a7b8c9d0e1"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

_ACTIVE = "status IN ('queued', 'running')"


def upgrade() -> None:
    # Leftovers of an interrupted run would break the unique index; finished vectors stay.
    op.execute(f"UPDATE embedding_index_jobs SET status = 'failed' WHERE {_ACTIVE}")
    op.create_index(
        "uq_emb_job_active",
        "embedding_index_jobs",
        ["corpus_id", "snapshot_id", "model", "model_revision", "context_version"],
        unique=True,
        sqlite_where=sa.text(_ACTIVE),
        postgresql_where=sa.text(_ACTIVE),
    )


def downgrade() -> None:
    op.drop_index("uq_emb_job_active", table_name="embedding_index_jobs")
