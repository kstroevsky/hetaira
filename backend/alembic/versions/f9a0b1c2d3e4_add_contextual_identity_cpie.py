"""add contextual identity cpie

Revision ID: f9a0b1c2d3e4
Revises: e8f9a0b1c2d3
Create Date: 2026-12-31 16:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f9a0b1c2d3e4"
down_revision: str | None = "e8f9a0b1c2d3"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "profile_mention_resolutions",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("message_id", sa.String(36), nullable=False),
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("span_start", sa.Integer(), nullable=False),
        sa.Column("span_end", sa.Integer(), nullable=False),
        sa.Column("surface_nfc", sa.String(240), nullable=False),
        sa.Column("mention_kind", sa.String(32), nullable=False),
        sa.Column("speaker_id", sa.String(36), nullable=True),
        sa.Column("decision", sa.String(24), nullable=False),
        sa.Column("target_participant_id", sa.String(36), nullable=True),
        sa.Column("nil_cluster_id", sa.String(36), nullable=True),
        sa.Column("posterior_json", sa.JSON(), nullable=False),
        sa.Column("entropy", sa.Float(), nullable=False),
        sa.Column("method", sa.String(32), nullable=False),
        sa.Column("is_reply_to_target", sa.Boolean(), nullable=False),
        sa.Column("hard_filter_trace", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["speaker_id"], ["participants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "run_id", "message_id", "revision_id", "span_start", "span_end", name="uq_pmr_span"
        ),
    )
    op.create_index(
        "ix_pmr_snap_surface",
        "profile_mention_resolutions",
        ["corpus_id", "snapshot_id", "surface_nfc"],
    )
    op.create_index(
        "ix_pmr_target",
        "profile_mention_resolutions",
        ["corpus_id", "snapshot_id", "target_participant_id"],
    )
    op.create_index(
        "ix_pmr_l4",
        "profile_mention_resolutions",
        ["corpus_id", "snapshot_id", "decision", "is_reply_to_target"],
    )

    op.create_table(
        "profile_alias_posteriors",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("surface_nfc", sa.String(240), nullable=False),
        sa.Column("speaker_id", sa.String(36), nullable=True),
        sa.Column("candidate_id", sa.String(36), nullable=False),
        sa.Column("candidate_kind", sa.String(16), nullable=False),
        sa.Column("n_hard", sa.Integer(), nullable=False),
        sa.Column("n_human", sa.Integer(), nullable=False),
        sa.Column("probability", sa.Float(), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["speaker_id"], ["participants.id"], ondelete="CASCADE"),
    )
    op.create_index(
        "uq_pap_speaker",
        "profile_alias_posteriors",
        ["corpus_id", "snapshot_id", "surface_nfc", "speaker_id", "candidate_id"],
        unique=True,
        sqlite_where=sa.text("speaker_id IS NOT NULL"),
        postgresql_where=sa.text("speaker_id IS NOT NULL"),
    )
    op.create_index(
        "uq_pap_community",
        "profile_alias_posteriors",
        ["corpus_id", "snapshot_id", "surface_nfc", "candidate_id"],
        unique=True,
        sqlite_where=sa.text("speaker_id IS NULL"),
        postgresql_where=sa.text("speaker_id IS NULL"),
    )
    op.create_index(
        "ix_pap_corpus_snap",
        "profile_alias_posteriors",
        ["corpus_id", "snapshot_id", "surface_nfc"],
    )

    op.create_table(
        "profile_alias_discoveries",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("surface_nfc", sa.String(240), nullable=False),
        sa.Column("proposed_participant_id", sa.String(36), nullable=True),
        sa.Column("miner", sa.String(32), nullable=False),
        sa.Column("evidence_message_ids", sa.JSON(), nullable=False),
        sa.Column("speaker_ids", sa.JSON(), nullable=True),
        sa.Column("day_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["proposed_participant_id"], ["participants.id"], ondelete="CASCADE"
        ),
    )
    op.create_index(
        "ix_pad_corpus_snap", "profile_alias_discoveries", ["corpus_id", "snapshot_id", "status"]
    )
    op.create_index(
        "ix_pad_snap_surface",
        "profile_alias_discoveries",
        ["corpus_id", "snapshot_id", "surface_nfc"],
    )

    op.create_table(
        "profile_nil_clusters",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("nil_kind", sa.String(24), nullable=False),
        sa.Column("label_nfc", sa.String(240), nullable=False),
        sa.Column("speaker_id", sa.String(36), nullable=True),
        sa.Column("evidence_message_ids", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["speaker_id"], ["participants.id"], ondelete="CASCADE"),
    )
    op.create_index(
        "ix_pnc_corpus_snap", "profile_nil_clusters", ["corpus_id", "snapshot_id", "speaker_id"]
    )
    op.create_index(
        "ix_pnc_snap_label", "profile_nil_clusters", ["corpus_id", "snapshot_id", "label_nfc"]
    )

    op.create_table(
        "identity_merge_candidates",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_a_id", sa.String(36), nullable=False),
        sa.Column("participant_b_id", sa.String(36), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("channels_json", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("actor", sa.String(120), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_a_id"], ["participants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_b_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "corpus_id",
            "snapshot_id",
            "participant_a_id",
            "participant_b_id",
            "status",
            name="uq_imc_pair_status",
        ),
    )
    op.create_index(
        "ix_imc_corpus_snap", "identity_merge_candidates", ["corpus_id", "snapshot_id", "status"]
    )

    op.create_table(
        "profile_disambiguation_queue",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("surface_nfc", sa.String(240), nullable=False),
        sa.Column("speaker_id", sa.String(36), nullable=True),
        sa.Column("mention_count", sa.Integer(), nullable=False),
        sa.Column("entropy", sa.Float(), nullable=False),
        sa.Column("leverage", sa.Float(), nullable=False),
        sa.Column("sample_resolution_ids", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("decided_target_id", sa.String(36), nullable=True),
        sa.Column("decided_kind", sa.String(16), nullable=True),
        sa.Column("actor", sa.String(120), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["speaker_id"], ["participants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["decided_target_id"], ["participants.id"], ondelete="CASCADE"),
    )
    op.create_index(
        "ix_pdq_corpus_snap", "profile_disambiguation_queue", ["corpus_id", "snapshot_id", "status"]
    )
    op.create_index(
        "ix_pdq_open_leverage",
        "profile_disambiguation_queue",
        ["corpus_id", "snapshot_id", "status", "leverage"],
    )


def downgrade() -> None:
    op.drop_index("ix_pdq_open_leverage", table_name="profile_disambiguation_queue")
    op.drop_index("ix_pdq_corpus_snap", table_name="profile_disambiguation_queue")
    op.drop_table("profile_disambiguation_queue")
    op.drop_index("ix_imc_corpus_snap", table_name="identity_merge_candidates")
    op.drop_table("identity_merge_candidates")
    op.drop_index("ix_pnc_snap_label", table_name="profile_nil_clusters")
    op.drop_index("ix_pnc_corpus_snap", table_name="profile_nil_clusters")
    op.drop_table("profile_nil_clusters")
    op.drop_index("ix_pad_snap_surface", table_name="profile_alias_discoveries")
    op.drop_index("ix_pad_corpus_snap", table_name="profile_alias_discoveries")
    op.drop_table("profile_alias_discoveries")
    op.drop_index("ix_pap_corpus_snap", table_name="profile_alias_posteriors")
    op.drop_index("uq_pap_community", table_name="profile_alias_posteriors")
    op.drop_index("uq_pap_speaker", table_name="profile_alias_posteriors")
    op.drop_table("profile_alias_posteriors")
    op.drop_index("ix_pmr_l4", table_name="profile_mention_resolutions")
    op.drop_index("ix_pmr_target", table_name="profile_mention_resolutions")
    op.drop_index("ix_pmr_snap_surface", table_name="profile_mention_resolutions")
    op.drop_table("profile_mention_resolutions")
