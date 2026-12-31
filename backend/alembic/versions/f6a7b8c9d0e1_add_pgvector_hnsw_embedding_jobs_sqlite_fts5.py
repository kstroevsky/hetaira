"""add pgvector halfvec HNSW indexes, embedding_index_jobs, and SQLite FTS5 triggers

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d1
Create Date: 2026-12-24 02:35:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f6a7b8c9d0e1"
down_revision: str | None = "e5f6a7b8c9d1"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

_PGVECTOR_HALFVEC_DIMS = (384, 768, 1024)


def upgrade() -> None:
    op.create_table(
        "embedding_index_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("corpus_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("model", sa.String(length=160), nullable=False),
        sa.Column("model_revision", sa.String(length=120), nullable=False),
        sa.Column("context_version", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("backend", sa.String(length=32), nullable=False),
        sa.Column("total_turns", sa.Integer(), nullable=False),
        sa.Column("processed_turns", sa.Integer(), nullable=False),
        sa.Column("indexed_new", sa.Integer(), nullable=False),
        sa.Column("already_present", sa.Integer(), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("last_message_id", sa.String(length=36), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_embedding_index_jobs_corpus_id"),
        "embedding_index_jobs",
        ["corpus_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_embedding_index_jobs_snapshot_id"),
        "embedding_index_jobs",
        ["snapshot_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_embedding_index_jobs_status"),
        "embedding_index_jobs",
        ["status"],
        unique=False,
    )
    op.create_index(
        "ix_emb_job_scope",
        "embedding_index_jobs",
        ["corpus_id", "snapshot_id", "model", "model_revision", "status"],
        unique=False,
    )

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
        for dim in _PGVECTOR_HALFVEC_DIMS:
            op.execute(
                f"CREATE INDEX IF NOT EXISTS ix_snap_turn_emb_hnsw_halfvec_{dim} "
                "ON snapshot_turn_embeddings "
                f"USING hnsw ((embedding_vec::halfvec({dim})) halfvec_cosine_ops) "
                "WITH (m = 16, ef_construction = 64) "
                f"WHERE dimensions = {dim} AND embedding_vec IS NOT NULL"
            )
    elif bind.dialect.name == "sqlite":
        op.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS message_revisions_fts "
            "USING fts5(text, content='message_revisions', content_rowid='rowid', "
            "tokenize='unicode61')"
        )
        op.execute(
            "CREATE TRIGGER IF NOT EXISTS message_revisions_fts_ai "
            "AFTER INSERT ON message_revisions BEGIN "
            "INSERT INTO message_revisions_fts(rowid, text) VALUES (new.rowid, new.text); "
            "END"
        )
        op.execute(
            "CREATE TRIGGER IF NOT EXISTS message_revisions_fts_ad "
            "AFTER DELETE ON message_revisions BEGIN "
            "INSERT INTO message_revisions_fts(message_revisions_fts, rowid, text) "
            "VALUES ('delete', old.rowid, old.text); "
            "END"
        )
        op.execute(
            "CREATE TRIGGER IF NOT EXISTS message_revisions_fts_au "
            "AFTER UPDATE ON message_revisions BEGIN "
            "INSERT INTO message_revisions_fts(message_revisions_fts, rowid, text) "
            "VALUES ('delete', old.rowid, old.text); "
            "INSERT INTO message_revisions_fts(rowid, text) VALUES (new.rowid, new.text); "
            "END"
        )
        op.execute("INSERT INTO message_revisions_fts(message_revisions_fts) VALUES('rebuild')")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for dim in _PGVECTOR_HALFVEC_DIMS:
            op.execute(f"DROP INDEX IF EXISTS ix_snap_turn_emb_hnsw_halfvec_{dim}")
    elif bind.dialect.name == "sqlite":
        op.execute("DROP TRIGGER IF EXISTS message_revisions_fts_au")
        op.execute("DROP TRIGGER IF EXISTS message_revisions_fts_ad")
        op.execute("DROP TRIGGER IF EXISTS message_revisions_fts_ai")
        op.execute("DROP TABLE IF EXISTS message_revisions_fts")

    op.drop_index("ix_emb_job_scope", table_name="embedding_index_jobs")
    op.drop_index(op.f("ix_embedding_index_jobs_status"), table_name="embedding_index_jobs")
    op.drop_index(op.f("ix_embedding_index_jobs_snapshot_id"), table_name="embedding_index_jobs")
    op.drop_index(op.f("ix_embedding_index_jobs_corpus_id"), table_name="embedding_index_jobs")
    op.drop_table("embedding_index_jobs")
