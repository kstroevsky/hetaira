"""add immutable payload chunks

Revision ID: c0d1e2f3a4b5
Revises: b9c0d1e2f3a4
Create Date: 2026-09-27 04:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c0d1e2f3a4b5"
down_revision: str | None = "b9c0d1e2f3a4"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "immutable_payload_chunks",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("payload_kind", sa.String(length=120), nullable=False),
        sa.Column("storage_format", sa.String(length=80), nullable=False),
        sa.Column("object_hash", sa.String(length=64), nullable=False),
        sa.Column("object_size_bytes", sa.Integer(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("revision_ids", sa.JSON(), nullable=False),
        sa.Column("row_map_hash", sa.String(length=64), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=True),
        sa.Column("dtype", sa.String(length=40), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "run_id",
            "payload_kind",
            "object_hash",
            name="uq_payload_chunk_run_object",
        ),
    )
    for column in (
        "snapshot_id",
        "run_id",
        "payload_kind",
        "storage_format",
        "object_hash",
        "row_map_hash",
    ):
        op.create_index(
            op.f(f"ix_immutable_payload_chunks_{column}"),
            "immutable_payload_chunks",
            [column],
            unique=False,
        )
    with op.batch_alter_table("annotations") as batch:
        batch.add_column(sa.Column("payload_chunk_id", sa.String(length=36)))
        batch.add_column(sa.Column("payload_row_index", sa.Integer()))
        batch.create_foreign_key(
            "fk_annotations_payload_chunk",
            "immutable_payload_chunks",
            ["payload_chunk_id"],
            ["id"],
            ondelete="RESTRICT",
        )
    op.create_index(
        op.f("ix_annotations_payload_chunk_id"),
        "annotations",
        ["payload_chunk_id"],
        unique=False,
    )
    with op.batch_alter_table("message_features") as batch:
        batch.add_column(sa.Column("payload_chunk_id", sa.String(length=36)))
        batch.add_column(sa.Column("payload_row_index", sa.Integer()))
        batch.create_foreign_key(
            "fk_message_features_payload_chunk",
            "immutable_payload_chunks",
            ["payload_chunk_id"],
            ["id"],
            ondelete="RESTRICT",
        )
    op.create_index(
        op.f("ix_message_features_payload_chunk_id"),
        "message_features",
        ["payload_chunk_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_message_features_payload_chunk_id"), table_name="message_features")
    with op.batch_alter_table("message_features") as batch:
        batch.drop_constraint("fk_message_features_payload_chunk", type_="foreignkey")
        batch.drop_column("payload_row_index")
        batch.drop_column("payload_chunk_id")
    op.drop_index(op.f("ix_annotations_payload_chunk_id"), table_name="annotations")
    with op.batch_alter_table("annotations") as batch:
        batch.drop_constraint("fk_annotations_payload_chunk", type_="foreignkey")
        batch.drop_column("payload_row_index")
        batch.drop_column("payload_chunk_id")
    op.drop_table("immutable_payload_chunks")
