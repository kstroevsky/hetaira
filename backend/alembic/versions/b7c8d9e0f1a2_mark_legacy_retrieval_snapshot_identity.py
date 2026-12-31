"""mark legacy retrieval snapshot identity

Revision ID: b7c8d9e0f1a2
Revises: a6b7c8d9e0f1
Create Date: 2026-09-28 02:10:00
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa

from alembic import op

revision: str = "b7c8d9e0f1a2"
down_revision: str | None = "a6b7c8d9e0f1"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def _identity_backfill(
    snapshot_id: str,
    filters: object,
) -> tuple[str, dict[str, Any]]:
    explicit_snapshot_id = filters.get("snapshot_id") if isinstance(filters, dict) else None
    if explicit_snapshot_id == snapshot_id:
        return (
            "EXPLICIT",
            {
                "basis": "persisted_retrieval_filter_snapshot_id",
                "snapshot_id": snapshot_id,
                "backfill": "derived_from_existing_trace_filter",
            },
        )
    return (
        "UNKNOWN",
        {
            "basis": "legacy_pre_snapshot_retrieval_trace",
            "reason": "historical_retrieval_did_not_record_snapshot_identity",
            "compatibility_snapshot_id": snapshot_id,
            "compatibility_snapshot_role": "legacy_migration_anchor_not_historical_identity",
        },
    )


def upgrade() -> None:
    op.add_column(
        "retrieval_traces",
        sa.Column("snapshot_identity_status", sa.String(length=24), nullable=True),
    )
    op.add_column(
        "retrieval_traces",
        sa.Column("snapshot_identity_provenance", sa.JSON(), nullable=True),
    )

    retrieval_traces = sa.table(
        "retrieval_traces",
        sa.column("id", sa.String(length=36)),
        sa.column("snapshot_id", sa.String(length=36)),
        sa.column("filters", sa.JSON()),
        sa.column("snapshot_identity_status", sa.String(length=24)),
        sa.column("snapshot_identity_provenance", sa.JSON()),
    )
    bind = op.get_bind()
    rows = bind.execute(
        sa.select(
            retrieval_traces.c.id,
            retrieval_traces.c.snapshot_id,
            retrieval_traces.c.filters,
        )
    ).mappings()
    for row in rows:
        status, provenance = _identity_backfill(row["snapshot_id"], row["filters"])
        bind.execute(
            sa.update(retrieval_traces)
            .where(retrieval_traces.c.id == row["id"])
            .values(
                snapshot_identity_status=status,
                snapshot_identity_provenance=provenance,
            )
        )

    with op.batch_alter_table("retrieval_traces") as batch:
        batch.alter_column("snapshot_identity_status", nullable=False)
        batch.alter_column("snapshot_identity_provenance", nullable=False)
        batch.create_index(
            "ix_retrieval_traces_snapshot_identity_status",
            ["snapshot_identity_status"],
        )


def downgrade() -> None:
    with op.batch_alter_table("retrieval_traces") as batch:
        batch.drop_index("ix_retrieval_traces_snapshot_identity_status")
        batch.drop_column("snapshot_identity_provenance")
        batch.drop_column("snapshot_identity_status")
