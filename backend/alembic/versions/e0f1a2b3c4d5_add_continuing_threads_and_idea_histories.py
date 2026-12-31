"""add continuing_threads, continuing_thread_memberships, and continuing_thread_links

Revision ID: e0f1a2b3c4d5
Revises: d9e0f1a2b3c4
Create Date: 2026-12-20 20:40:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e0f1a2b3c4d5"
down_revision: str | None = "d9e0f1a2b3c4"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "continuing_threads",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "corpus_id",
            sa.String(length=36),
            sa.ForeignKey("corpora.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "snapshot_id",
            sa.String(length=36),
            sa.ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("thread_key", sa.String(length=160), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "predecessor_id",
            sa.String(length=36),
            sa.ForeignKey("continuing_threads.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("topic_summary", sa.Text(), nullable=False),
        sa.Column("debate_category", sa.String(length=40), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("reviewer", sa.String(length=120), nullable=False),
        sa.Column("idempotency_key", sa.String(length=120), nullable=True),
        sa.Column("membership_hash", sa.String(length=64), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.UniqueConstraint(
            "corpus_id",
            "thread_key",
            "version",
            name="uq_continuing_thread_key_version",
        ),
        sa.UniqueConstraint(
            "corpus_id",
            "idempotency_key",
            name="uq_continuing_thread_corpus_idempotency",
        ),
    )
    op.create_index("ix_continuing_threads_corpus_id", "continuing_threads", ["corpus_id"])
    op.create_index("ix_continuing_threads_snapshot_id", "continuing_threads", ["snapshot_id"])
    op.create_index("ix_continuing_threads_thread_key", "continuing_threads", ["thread_key"])
    op.create_index(
        "ix_continuing_threads_membership_hash", "continuing_threads", ["membership_hash"]
    )
    op.create_index("ix_continuing_threads_content_hash", "continuing_threads", ["content_hash"])

    op.create_table(
        "continuing_thread_memberships",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "thread_id",
            sa.String(length=36),
            sa.ForeignKey("continuing_threads.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "message_id",
            sa.String(length=36),
            sa.ForeignKey("messages.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "revision_id",
            sa.String(length=36),
            sa.ForeignKey("message_revisions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("episode_index", sa.Integer(), nullable=False),
        sa.Column("position_in_thread", sa.Integer(), nullable=False),
        sa.Column("transition_kind", sa.String(length=40), nullable=False),
        sa.Column("branch_label", sa.String(length=120), nullable=False),
        sa.Column("membership_status", sa.String(length=32), nullable=False),
        sa.Column("attribution_note", sa.Text(), nullable=False),
        sa.UniqueConstraint(
            "thread_id",
            "message_id",
            name="uq_continuing_thread_member_msg",
        ),
    )
    op.create_index(
        "ix_continuing_thread_memberships_thread_id",
        "continuing_thread_memberships",
        ["thread_id"],
    )
    op.create_index(
        "ix_continuing_thread_memberships_message_id",
        "continuing_thread_memberships",
        ["message_id"],
    )
    op.create_index(
        "ix_continuing_thread_memberships_revision_id",
        "continuing_thread_memberships",
        ["revision_id"],
    )

    op.create_table(
        "continuing_thread_links",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "thread_id",
            sa.String(length=36),
            sa.ForeignKey("continuing_threads.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "source_message_id",
            sa.String(length=36),
            sa.ForeignKey("messages.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "source_revision_id",
            sa.String(length=36),
            sa.ForeignKey("message_revisions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "target_message_id",
            sa.String(length=36),
            sa.ForeignKey("messages.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "target_revision_id",
            sa.String(length=36),
            sa.ForeignKey("message_revisions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("link_kind", sa.String(length=40), nullable=False),
        sa.Column("evidence_rationale", sa.Text(), nullable=False),
        sa.Column("time_gap_hours", sa.Float(), nullable=True),
        sa.Column("provenance", sa.JSON(), nullable=False),
        sa.Column("review_status", sa.String(length=32), nullable=False),
        sa.Column("reviewer", sa.String(length=120), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=False),
        sa.UniqueConstraint(
            "thread_id",
            "source_message_id",
            "target_message_id",
            "link_kind",
            name="uq_continuing_thread_link_edge",
        ),
    )
    op.create_index(
        "ix_continuing_thread_links_thread_id",
        "continuing_thread_links",
        ["thread_id"],
    )
    op.create_index(
        "ix_continuing_thread_links_source_message_id",
        "continuing_thread_links",
        ["source_message_id"],
    )
    op.create_index(
        "ix_continuing_thread_links_source_revision_id",
        "continuing_thread_links",
        ["source_revision_id"],
    )
    op.create_index(
        "ix_continuing_thread_links_target_message_id",
        "continuing_thread_links",
        ["target_message_id"],
    )
    op.create_index(
        "ix_continuing_thread_links_target_revision_id",
        "continuing_thread_links",
        ["target_revision_id"],
    )


def downgrade() -> None:
    op.drop_table("continuing_thread_links")
    op.drop_table("continuing_thread_memberships")
    op.drop_table("continuing_threads")
