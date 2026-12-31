"""add tone tables

Revision ID: b5c6d7e8f9a0
Revises: d0e1f2a3b4c5
Create Date: 2026-12-31 16:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b5c6d7e8f9a0"
down_revision: str | None = "d0e1f2a3b4c5"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "snapshot_tone_facts",
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("message_id", sa.String(36), nullable=False),
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("cue_version", sa.String(40), nullable=False),
        sa.Column("codebook_version", sa.String(40), nullable=False),
        sa.Column("cues", sa.BigInteger(), nullable=False),
        sa.Column("cue_class", sa.String(12), nullable=False),
        sa.Column("talk_id", sa.String(36), nullable=False),
        sa.Column("activity_day", sa.Integer(), nullable=False),
        sa.Column("answers_message_id", sa.String(36), nullable=True),
        sa.Column("answers_basis", sa.String(16), nullable=True),
        sa.Column("next_message_id", sa.String(36), nullable=True),
        sa.Column("next_gap_seconds", sa.Integer(), nullable=True),
        sa.Column("next_turn_missing", sa.Boolean(), nullable=False),
        sa.Column("before_class", sa.String(16), nullable=False),
        sa.Column("after_class", sa.String(16), nullable=False),
        sa.Column("feeling", sa.String(32), nullable=True),
        sa.Column("feeling_whose", sa.String(16), nullable=True),
        sa.Column("feeling_negated", sa.Boolean(), nullable=True),
        sa.Column("ellipsis", sa.Boolean(), nullable=False),
        sa.Column("elong", sa.Boolean(), nullable=False),
        sa.Column("dimin", sa.Boolean(), nullable=False),
        sa.Column("codeswitch", sa.Boolean(), nullable=False),
        sa.Column("deadpan_candidate", sa.Boolean(), nullable=False),
        sa.Column("target_present", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("snapshot_id", "message_id"),
    )
    op.create_index(
        "ix_tone_facts_snap_class_msg",
        "snapshot_tone_facts",
        ["snapshot_id", "cue_class", "message_id"],
    )
    op.create_index("ix_tone_facts_snap_talk", "snapshot_tone_facts", ["snapshot_id", "talk_id"])
    op.create_index(
        "ix_tone_facts_corpus_snap", "snapshot_tone_facts", ["corpus_id", "snapshot_id"]
    )

    op.create_table(
        "snapshot_sign_uses",
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("message_id", sa.String(36), nullable=False),
        sa.Column("sign_key", sa.String(120), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("sign_kind", sa.String(24), nullable=False),
        sa.Column("place", sa.String(12), nullable=False),
        sa.Column("run_length", sa.Integer(), nullable=False),
        sa.Column("start_codepoint", sa.Integer(), nullable=False),
        sa.Column("end_codepoint", sa.Integer(), nullable=False),
        sa.Column("sign_version", sa.String(40), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("snapshot_id", "message_id", "sign_key", "ordinal"),
    )
    op.create_index("ix_sign_uses_corpus_snap", "snapshot_sign_uses", ["corpus_id", "snapshot_id"])

    op.create_table(
        "chat_dictionary_entries",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("sign_key", sa.String(120), nullable=False),
        sa.Column("gloss", sa.Text(), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("participant_id", sa.String(36), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("supersedes_id", sa.String(36), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
    )
    op.create_index(
        "ix_chat_dictionary_corpus", "chat_dictionary_entries", ["corpus_id", "sign_key", "status"]
    )
    op.create_index(
        "uq_chat_dictionary_active_community",
        "chat_dictionary_entries",
        ["corpus_id", "sign_key"],
        unique=True,
        sqlite_where=sa.text("status = 'active' AND participant_id IS NULL"),
        postgresql_where=sa.text("status = 'active' AND participant_id IS NULL"),
    )
    op.create_index(
        "uq_chat_dictionary_active_personal",
        "chat_dictionary_entries",
        ["corpus_id", "sign_key", "participant_id"],
        unique=True,
        sqlite_where=sa.text("status = 'active' AND participant_id IS NOT NULL"),
        postgresql_where=sa.text("status = 'active' AND participant_id IS NOT NULL"),
    )

    op.create_table(
        "reaction_gloss_entries",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("sign_key", sa.String(120), nullable=False),
        sa.Column("gloss", sa.Text(), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("participant_id", sa.String(36), nullable=True),
        sa.Column("ironic_flag", sa.Boolean(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("supersedes_id", sa.String(36), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
    )
    op.create_index(
        "ix_reaction_gloss_corpus", "reaction_gloss_entries", ["corpus_id", "sign_key", "status"]
    )
    op.create_index(
        "uq_reaction_gloss_active_community",
        "reaction_gloss_entries",
        ["corpus_id", "sign_key"],
        unique=True,
        sqlite_where=sa.text("status = 'active' AND participant_id IS NULL"),
        postgresql_where=sa.text("status = 'active' AND participant_id IS NULL"),
    )
    op.create_index(
        "uq_reaction_gloss_active_personal",
        "reaction_gloss_entries",
        ["corpus_id", "sign_key", "participant_id"],
        unique=True,
        sqlite_where=sa.text("status = 'active' AND participant_id IS NOT NULL"),
        postgresql_where=sa.text("status = 'active' AND participant_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_reaction_gloss_active_personal", table_name="reaction_gloss_entries")
    op.drop_index("uq_reaction_gloss_active_community", table_name="reaction_gloss_entries")
    op.drop_index("ix_reaction_gloss_corpus", table_name="reaction_gloss_entries")
    op.drop_table("reaction_gloss_entries")
    op.drop_index("uq_chat_dictionary_active_personal", table_name="chat_dictionary_entries")
    op.drop_index("uq_chat_dictionary_active_community", table_name="chat_dictionary_entries")
    op.drop_index("ix_chat_dictionary_corpus", table_name="chat_dictionary_entries")
    op.drop_table("chat_dictionary_entries")
    op.drop_index("ix_sign_uses_corpus_snap", table_name="snapshot_sign_uses")
    op.drop_table("snapshot_sign_uses")
    op.drop_index("ix_tone_facts_corpus_snap", table_name="snapshot_tone_facts")
    op.drop_index("ix_tone_facts_snap_talk", table_name="snapshot_tone_facts")
    op.drop_index("ix_tone_facts_snap_class_msg", table_name="snapshot_tone_facts")
    op.drop_table("snapshot_tone_facts")
