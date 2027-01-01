"""add culture memory and norms

Revision ID: c9d0e1f2a3b5
Revises: b1c2d3e4f5a6
Create Date: 2026-12-31 16:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c9d0e1f2a3b5"
down_revision: str | None = "b1c2d3e4f5a6"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "culture_phrase_lineages",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("phrase_key", sa.String(160), nullable=False),
        sa.Column("variant_keys", sa.JSON(), nullable=False),
        sa.Column("origin_message_id", sa.String(36), nullable=False),
        sa.Column("origin_revision_id", sa.String(36), nullable=False),
        sa.Column("origin_span_start", sa.Integer(), nullable=False),
        sa.Column("origin_span_end", sa.Integer(), nullable=False),
        sa.Column("origin_participant_id", sa.String(36), nullable=True),
        sa.Column("state_lifecycle", sa.String(24), nullable=False),
        sa.Column("peak_day", sa.Integer(), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["origin_message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["origin_revision_id"], ["message_revisions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["origin_participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("snapshot_id", "phrase_key", name="uq_cpl_snap_phrase"),
    )
    op.create_index(
        "ix_cpl_corpus_snap", "culture_phrase_lineages", ["corpus_id", "snapshot_id", "phrase_key"]
    )

    op.create_table(
        "culture_lore_moments",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("message_id", sa.String(36), nullable=False),
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("talk_id", sa.String(36), nullable=True),
        sa.Column("lore_score", sa.Float(), nullable=False),
        sa.Column("backref_count", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("snapshot_id", "message_id", name="uq_clm_snap_msg"),
    )
    op.create_index(
        "ix_clm_corpus_snap", "culture_lore_moments", ["corpus_id", "snapshot_id", "message_id"]
    )

    op.create_table(
        "culture_norm_events",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("talk_id", sa.String(36), nullable=False),
        sa.Column("t0_day", sa.Integer(), nullable=False),
        sa.Column("pattern_hits", sa.Integer(), nullable=False),
        sa.Column("speaker_count", sa.Integer(), nullable=False),
        sa.Column("behaviour_key", sa.String(40), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("snapshot_id", "talk_id", "behaviour_key", name="uq_cne"),
    )
    op.create_index(
        "ix_cne_corpus_snap", "culture_norm_events", ["corpus_id", "snapshot_id", "talk_id"]
    )

    op.create_table(
        "culture_its_results",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("event_id", sa.String(36), nullable=False),
        sa.Column("beta_level", sa.Float(), nullable=True),
        sa.Column("beta_slope", sa.Float(), nullable=True),
        sa.Column("low", sa.Float(), nullable=True),
        sa.Column("high", sa.Float(), nullable=True),
        sa.Column("placebo_p", sa.Float(), nullable=True),
        sa.Column("kitagawa_within", sa.Float(), nullable=True),
        sa.Column("kitagawa_mix", sa.Float(), nullable=True),
        sa.Column("manski_low", sa.Float(), nullable=True),
        sa.Column("manski_high", sa.Float(), nullable=True),
        sa.Column("matched_cohort_delta", sa.Float(), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["event_id"], ["culture_norm_events.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("event_id", name="uq_cir_event"),
    )
    op.create_index(
        "ix_cir_corpus_snap", "culture_its_results", ["corpus_id", "snapshot_id", "event_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_cir_corpus_snap", table_name="culture_its_results")
    op.drop_table("culture_its_results")
    op.drop_index("ix_cne_corpus_snap", table_name="culture_norm_events")
    op.drop_table("culture_norm_events")
    op.drop_index("ix_clm_corpus_snap", table_name="culture_lore_moments")
    op.drop_table("culture_lore_moments")
    op.drop_index("ix_cpl_corpus_snap", table_name="culture_phrase_lineages")
    op.drop_table("culture_phrase_lineages")
