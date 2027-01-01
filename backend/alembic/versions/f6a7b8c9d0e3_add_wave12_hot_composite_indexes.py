"""add wave12 hot composite indexes

Revision ID: f6a7b8c9d0e3
Revises: e5f6a7b8c9d2
Create Date: 2026-12-31 23:50:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "f6a7b8c9d0e3"
down_revision: str | None = "e5f6a7b8c9d2"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_person_findings_corpus_snap_run_person",
        "person_findings",
        ["corpus_id", "snapshot_id", "run_id", "participant_id"],
    )
    op.create_index(
        "ix_sign_uses_corpus_snap_key",
        "snapshot_sign_uses",
        ["corpus_id", "snapshot_id", "sign_key"],
    )


def downgrade() -> None:
    op.drop_index("ix_sign_uses_corpus_snap_key", table_name="snapshot_sign_uses")
    op.drop_index(
        "ix_person_findings_corpus_snap_run_person", table_name="person_findings"
    )
