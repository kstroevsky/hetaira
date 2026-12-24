"""add snapshot_turn_embeddings table with pgvector + SQLite float32 parity

Revision ID: e5f6a7b8c9d1
Revises: d4e5f6a7b8c0
Create Date: 2026-12-24 02:10:00
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.types import UserDefinedType

from alembic import op

revision: str = "e5f6a7b8c9d1"
down_revision: str | None = "d4e5f6a7b8c0"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


class _PgVectorColumnType(UserDefinedType):
    cache_ok = True

    def get_col_spec(self, **_kw: Any) -> str:
        return "vector"


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "snapshot_turn_embeddings",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("corpus_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("message_id", sa.String(length=36), nullable=False),
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("model", sa.String(length=160), nullable=False),
        sa.Column("model_revision", sa.String(length=120), nullable=False),
        sa.Column("context_version", sa.String(length=32), nullable=False),
        sa.Column("context_hash", sa.String(length=64), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("embedding_blob", sa.LargeBinary(), nullable=False),
        sa.Column(
            "embedding_vec",
            _PgVectorColumnType().with_variant(sa.Text(), "sqlite"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "message_id",
            "revision_id",
            "model",
            "model_revision",
            "context_version",
            name="uq_snap_turn_emb_identity",
        ),
    )
    op.create_index(
        op.f("ix_snapshot_turn_embeddings_corpus_id"),
        "snapshot_turn_embeddings",
        ["corpus_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_snapshot_turn_embeddings_snapshot_id"),
        "snapshot_turn_embeddings",
        ["snapshot_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_snapshot_turn_embeddings_message_id"),
        "snapshot_turn_embeddings",
        ["message_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_snapshot_turn_embeddings_revision_id"),
        "snapshot_turn_embeddings",
        ["revision_id"],
        unique=False,
    )
    op.create_index(
        "ix_snap_turn_emb_scope",
        "snapshot_turn_embeddings",
        ["corpus_id", "snapshot_id", "model", "model_revision", "context_version"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_snap_turn_emb_scope", table_name="snapshot_turn_embeddings")
    op.drop_index(
        op.f("ix_snapshot_turn_embeddings_revision_id"),
        table_name="snapshot_turn_embeddings",
    )
    op.drop_index(
        op.f("ix_snapshot_turn_embeddings_message_id"),
        table_name="snapshot_turn_embeddings",
    )
    op.drop_index(
        op.f("ix_snapshot_turn_embeddings_snapshot_id"),
        table_name="snapshot_turn_embeddings",
    )
    op.drop_index(
        op.f("ix_snapshot_turn_embeddings_corpus_id"),
        table_name="snapshot_turn_embeddings",
    )
    op.drop_table("snapshot_turn_embeddings")
