"""fix payload chunk identity

Revision ID: c1d2e3f4a5b6
Revises: c0d1e2f3a4b5
Create Date: 2026-09-27 04:20:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "c1d2e3f4a5b6"
down_revision: str | None = "c0d1e2f3a4b5"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("immutable_payload_chunks") as batch:
        batch.drop_constraint("uq_payload_chunk_run_object", type_="unique")
        batch.create_unique_constraint(
            "uq_payload_chunk_run_object",
            [
                "snapshot_id",
                "run_id",
                "payload_kind",
                "object_hash",
                "row_map_hash",
            ],
        )


def downgrade() -> None:
    with op.batch_alter_table("immutable_payload_chunks") as batch:
        batch.drop_constraint("uq_payload_chunk_run_object", type_="unique")
        batch.create_unique_constraint(
            "uq_payload_chunk_run_object",
            ["snapshot_id", "run_id", "payload_kind", "object_hash"],
        )
