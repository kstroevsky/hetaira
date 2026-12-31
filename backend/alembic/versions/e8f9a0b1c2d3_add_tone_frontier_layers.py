"""add tone frontier layers

Revision ID: e8f9a0b1c2d3
Revises: d7e8f9a0b1c2
Create Date: 2026-12-31 16:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e8f9a0b1c2d3"
down_revision: str | None = "d7e8f9a0b1c2"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "snapshot_voice_facts",
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("message_id", sa.String(36), nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("voice_kind", sa.String(16), nullable=False),
        sa.Column("voice_basis", sa.String(16), nullable=False),
        sa.Column("quote_start", sa.Integer(), nullable=True),
        sa.Column("quote_end", sa.Integer(), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("snapshot_id", "message_id"),
    )
    op.create_index(
        "ix_voice_facts_corpus_snap", "snapshot_voice_facts", ["corpus_id", "snapshot_id"]
    )

    op.create_table(
        "snapshot_irony_pairs",
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("message_id", sa.String(36), nullable=False),
        sa.Column("next_message_id", sa.String(36), nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("candidate", sa.Boolean(), nullable=False),
        sa.Column("owner_collision", sa.Boolean(), nullable=True),
        sa.Column("repair_outcome", sa.String(16), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["next_message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("snapshot_id", "message_id"),
    )
    op.create_index(
        "ix_irony_pairs_corpus_snap", "snapshot_irony_pairs", ["corpus_id", "snapshot_id"]
    )

    op.create_table(
        "snapshot_frame_facts",
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("message_id", sa.String(36), nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("topic_key", sa.String(120), nullable=False),
        sa.Column("frame_code", sa.String(16), nullable=False),
        sa.Column("frame_basis", sa.String(16), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("snapshot_id", "message_id", "topic_key"),
    )
    op.create_index(
        "ix_frame_facts_corpus_snap", "snapshot_frame_facts", ["corpus_id", "snapshot_id"]
    )

    op.create_table(
        "snapshot_reply_opportunities",
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("message_id", sa.String(36), nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("gap_seconds", sa.Integer(), nullable=True),
        sa.Column("censored", sa.Boolean(), nullable=False),
        sa.Column("hour_bin", sa.Integer(), nullable=False),
        sa.Column("audience", sa.Integer(), nullable=False),
        sa.Column("hazard_h", sa.Float(), nullable=True),
        sa.Column("chill_candidate", sa.Boolean(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("snapshot_id", "message_id"),
    )
    op.create_index(
        "ix_reply_opp_corpus_snap", "snapshot_reply_opportunities", ["corpus_id", "snapshot_id"]
    )

    op.create_table(
        "snapshot_talk_shapes",
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("talk_id", sa.String(36), nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("first_message_id", sa.String(36), nullable=False),
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("archetype", sa.String(24), nullable=False),
        sa.Column("n_messages", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["first_message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("snapshot_id", "talk_id"),
    )
    op.create_index(
        "ix_talk_shapes_corpus_snap", "snapshot_talk_shapes", ["corpus_id", "snapshot_id"]
    )

    op.create_table(
        "snapshot_lemma_shift",
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("lemma", sa.String(120), nullable=False),
        sa.Column("period_a", sa.String(16), nullable=False),
        sa.Column("period_b", sa.String(16), nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("n_a", sa.Integer(), nullable=False),
        sa.Column("n_b", sa.Integer(), nullable=False),
        sa.Column("apd", sa.Float(), nullable=True),
        sa.Column("prt", sa.Float(), nullable=True),
        sa.Column("shuffle_p", sa.Float(), nullable=True),
        sa.Column("freq_residual", sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("snapshot_id", "lemma", "period_a", "period_b"),
    )
    op.create_index(
        "ix_lemma_shift_corpus_snap", "snapshot_lemma_shift", ["corpus_id", "snapshot_id"]
    )

    op.create_table(
        "snapshot_reaction_cascades",
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("message_id", sa.String(36), nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("named_reactions", sa.Integer(), nullable=False),
        sa.Column("cascade", sa.Boolean(), nullable=False),
        sa.Column("reaction_then_text", sa.Boolean(), nullable=False),
        sa.Column("reaction_then_edit", sa.Boolean(), nullable=False),
        sa.Column("reaction_then_self_reply", sa.Boolean(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("snapshot_id", "message_id"),
    )
    op.create_index(
        "ix_reaction_cascades_corpus_snap",
        "snapshot_reaction_cascades",
        ["corpus_id", "snapshot_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_reaction_cascades_corpus_snap", table_name="snapshot_reaction_cascades")
    op.drop_table("snapshot_reaction_cascades")
    op.drop_index("ix_lemma_shift_corpus_snap", table_name="snapshot_lemma_shift")
    op.drop_table("snapshot_lemma_shift")
    op.drop_index("ix_talk_shapes_corpus_snap", table_name="snapshot_talk_shapes")
    op.drop_table("snapshot_talk_shapes")
    op.drop_index("ix_reply_opp_corpus_snap", table_name="snapshot_reply_opportunities")
    op.drop_table("snapshot_reply_opportunities")
    op.drop_index("ix_frame_facts_corpus_snap", table_name="snapshot_frame_facts")
    op.drop_table("snapshot_frame_facts")
    op.drop_index("ix_irony_pairs_corpus_snap", table_name="snapshot_irony_pairs")
    op.drop_table("snapshot_irony_pairs")
    op.drop_index("ix_voice_facts_corpus_snap", table_name="snapshot_voice_facts")
    op.drop_table("snapshot_voice_facts")
