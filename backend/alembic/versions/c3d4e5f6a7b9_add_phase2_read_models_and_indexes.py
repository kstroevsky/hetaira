"""add phase2 read epochs, snapshot message facts, persistent read cache, and hot indexes

Revision ID: c3d4e5f6a7b9
Revises: b2c3d4e5f6a8
Create Date: 2026-12-23 13:45:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c3d4e5f6a7b9"
down_revision: str | None = "b2c3d4e5f6a8"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "corpus_read_epochs",
        sa.Column("corpus_id", sa.String(length=36), nullable=False),
        sa.Column("base_seq", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column("discourse_seq", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column("claims_seq", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column("facets_seq", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("corpus_id"),
    )

    op.create_table(
        "snapshot_message_facts",
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("message_id", sa.String(length=36), nullable=False),
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("conversation_id", sa.String(length=36), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("day_utc", sa.String(length=10), nullable=False),
        sa.Column("char_count", sa.Integer(), nullable=False),
        sa.Column("length_stratum", sa.String(length=16), nullable=False),
        sa.Column("is_question", sa.Boolean(), nullable=False),
        sa.Column("message_type", sa.String(length=40), nullable=False, server_default="message"),
        sa.Column("external_id", sa.String(length=240), nullable=False),
        sa.Column("reply_to_external_id", sa.String(length=240), nullable=True),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("snapshot_id", "message_id"),
    )
    op.create_index(
        op.f("ix_snapshot_message_facts_revision_id"),
        "snapshot_message_facts",
        ["revision_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_snapshot_message_facts_conversation_id"),
        "snapshot_message_facts",
        ["conversation_id"],
        unique=False,
    )
    op.create_index(
        "ix_snapshot_message_facts_snap_sent_msg",
        "snapshot_message_facts",
        ["snapshot_id", "sent_at", "message_id"],
        unique=False,
    )

    op.create_table(
        "snapshot_read_cache",
        sa.Column("cache_key", sa.String(length=64), nullable=False),
        sa.Column("corpus_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("namespace", sa.String(length=48), nullable=False),
        sa.Column("etag", sa.String(length=64), nullable=False),
        sa.Column("payload_gzip", sa.LargeBinary(), nullable=False),
        sa.Column("payload_size", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("cache_key"),
    )
    op.create_index(
        op.f("ix_snapshot_read_cache_corpus_id"),
        "snapshot_read_cache",
        ["corpus_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_snapshot_read_cache_snapshot_id"),
        "snapshot_read_cache",
        ["snapshot_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_snapshot_read_cache_namespace"),
        "snapshot_read_cache",
        ["namespace"],
        unique=False,
    )
    op.create_index(
        op.f("ix_snapshot_read_cache_created_at"),
        "snapshot_read_cache",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_snapshot_read_cache_corpus_created",
        "snapshot_read_cache",
        ["corpus_id", "created_at"],
        unique=False,
    )

    # Tightened composite and partial indexes on hot analytical tables
    op.create_index(
        "ix_messages_conv_sent_id",
        "messages",
        ["conversation_id", "sent_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_messages_conv_reply_to_ext",
        "messages",
        ["conversation_id", "reply_to_external_id"],
        unique=False,
        postgresql_where=sa.text("reply_to_external_id IS NOT NULL"),
        sqlite_where=sa.text("reply_to_external_id IS NOT NULL"),
    )
    op.create_index(
        "ix_smr_snapshot_msg_rev",
        "snapshot_message_revisions",
        ["snapshot_id", "message_id", "revision_id"],
        unique=False,
    )
    op.create_index(
        "ix_response_relations_snapshot_annotation",
        "response_relations",
        ["snapshot_id", "annotation_id"],
        unique=False,
    )
    op.create_index(
        "ix_response_relations_explicit_endpoints",
        "response_relations",
        ["source_message_id", "target_message_id"],
        unique=False,
        postgresql_where=sa.text("explicit IS TRUE"),
        sqlite_where=sa.text("explicit = 1"),
    )
    op.create_index(
        "ix_annotations_active_kind_conf",
        "annotations",
        ["snapshot_id", "kind", "raw_confidence", "id"],
        unique=False,
        postgresql_where=sa.text("superseded_by IS NULL"),
        sqlite_where=sa.text("superseded_by IS NULL"),
    )
    op.create_index(
        "ix_discourse_relations_snap_run_status",
        "discourse_relations",
        ["snapshot_id", "run_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_analysis_runs_snap_type_status_created",
        "analysis_runs",
        ["snapshot_id", "run_type", "status", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_interp_placements_corpus_view_subj_lens",
        "interpretation_placements",
        ["corpus_id", "view_type", "subject_key", "lens"],
        unique=False,
    )
    op.create_index(
        "ix_continuing_threads_corpus_snap_key_ver",
        "continuing_threads",
        ["corpus_id", "snapshot_id", "thread_key", "version"],
        unique=False,
    )
    op.create_index(
        "ix_derivation_edges_run_src",
        "derivation_edges",
        ["run_id", "source_type", "source_id"],
        unique=False,
    )
    op.create_index(
        "ix_dep_invalidations_corpus_created",
        "dependency_invalidations",
        ["corpus_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_dep_invalidations_corpus_created", table_name="dependency_invalidations")
    op.drop_index("ix_derivation_edges_run_src", table_name="derivation_edges")
    op.drop_index("ix_continuing_threads_corpus_snap_key_ver", table_name="continuing_threads")
    op.drop_index(
        "ix_interp_placements_corpus_view_subj_lens", table_name="interpretation_placements"
    )
    op.drop_index("ix_analysis_runs_snap_type_status_created", table_name="analysis_runs")
    op.drop_index("ix_discourse_relations_snap_run_status", table_name="discourse_relations")
    op.drop_index("ix_annotations_active_kind_conf", table_name="annotations")
    op.drop_index("ix_response_relations_explicit_endpoints", table_name="response_relations")
    op.drop_index("ix_response_relations_snapshot_annotation", table_name="response_relations")
    op.drop_index("ix_smr_snapshot_msg_rev", table_name="snapshot_message_revisions")
    op.drop_index("ix_messages_conv_reply_to_ext", table_name="messages")
    op.drop_index("ix_messages_conv_sent_id", table_name="messages")

    op.drop_index("ix_snapshot_read_cache_corpus_created", table_name="snapshot_read_cache")
    op.drop_index(op.f("ix_snapshot_read_cache_created_at"), table_name="snapshot_read_cache")
    op.drop_index(op.f("ix_snapshot_read_cache_namespace"), table_name="snapshot_read_cache")
    op.drop_index(op.f("ix_snapshot_read_cache_snapshot_id"), table_name="snapshot_read_cache")
    op.drop_index(op.f("ix_snapshot_read_cache_corpus_id"), table_name="snapshot_read_cache")
    op.drop_table("snapshot_read_cache")

    op.drop_index("ix_snapshot_message_facts_snap_sent_msg", table_name="snapshot_message_facts")
    op.drop_index(
        op.f("ix_snapshot_message_facts_conversation_id"), table_name="snapshot_message_facts"
    )
    op.drop_index(
        op.f("ix_snapshot_message_facts_revision_id"), table_name="snapshot_message_facts"
    )
    op.drop_table("snapshot_message_facts")

    op.drop_table("corpus_read_epochs")
