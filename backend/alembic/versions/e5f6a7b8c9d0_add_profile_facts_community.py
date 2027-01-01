"""add profile facts community

Revision ID: e5f6a7b8c9d0
Revises: b5c6d7e8f9a0
Create Date: 2026-12-31 16:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e5f6a7b8c9d0"
down_revision: str | None = "b5c6d7e8f9a0"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "profile_fact_runs",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("rules_version", sa.String(40), nullable=False),
        sa.Column("config_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(40), nullable=True),
        sa.Column("summary", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
    )

    op.create_table(
        "profile_self_fact_claims",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("speaker_id", sa.String(36), nullable=False),
        sa.Column("target_id", sa.String(36), nullable=False),
        sa.Column("message_id", sa.String(36), nullable=False),
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("span_start", sa.Integer(), nullable=False),
        sa.Column("span_end", sa.Integer(), nullable=False),
        sa.Column("domain", sa.String(24), nullable=False),
        sa.Column("slot", sa.String(40), nullable=False),
        sa.Column("thing_norm", sa.String(240), nullable=False),
        sa.Column("modality", sa.String(32), nullable=False),
        sa.Column("polarity", sa.String(16), nullable=False),
        sa.Column("speech_act", sa.String(32), nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("supersedes_claim_id", sa.String(36), nullable=True),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("rule", sa.String(40), nullable=False),
        sa.Column("rules_version", sa.String(40), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["speaker_id"], ["participants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_id"], ["participants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "run_id",
            "message_id",
            "revision_id",
            "span_start",
            "span_end",
            "domain",
            "slot",
            name="uq_self_claim_span",
        ),
        sa.CheckConstraint("speaker_id = target_id", name="ck_self_speaker_eq_target"),
    )
    op.create_index(
        "ix_self_corpus_snap_target",
        "profile_self_fact_claims",
        ["corpus_id", "snapshot_id", "target_id"],
    )
    op.create_index(
        "ix_self_corpus_run_state", "profile_self_fact_claims", ["corpus_id", "run_id", "state"]
    )

    op.create_table(
        "profile_peer_fact_claims",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("speaker_id", sa.String(36), nullable=False),
        sa.Column("target_id", sa.String(36), nullable=False),
        sa.Column("message_id", sa.String(36), nullable=False),
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("span_start", sa.Integer(), nullable=False),
        sa.Column("span_end", sa.Integer(), nullable=False),
        sa.Column("address_span_start", sa.Integer(), nullable=True),
        sa.Column("address_span_end", sa.Integer(), nullable=True),
        sa.Column("resolution_method", sa.String(24), nullable=False),
        sa.Column("resolution_confidence", sa.Float(), nullable=False),
        sa.Column("audience", sa.String(24), nullable=True),
        sa.Column("domain", sa.String(24), nullable=False),
        sa.Column("slot", sa.String(40), nullable=False),
        sa.Column("thing_norm", sa.String(240), nullable=False),
        sa.Column("modality", sa.String(32), nullable=False),
        sa.Column("polarity", sa.String(16), nullable=False),
        sa.Column("speech_act", sa.String(32), nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("supersedes_claim_id", sa.String(36), nullable=True),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("rule", sa.String(40), nullable=False),
        sa.Column("rules_version", sa.String(40), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["speaker_id"], ["participants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_id"], ["participants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "run_id",
            "message_id",
            "revision_id",
            "span_start",
            "span_end",
            "domain",
            "slot",
            "target_id",
            name="uq_peer_claim_span",
        ),
        sa.CheckConstraint("speaker_id <> target_id", name="ck_peer_speaker_ne_target"),
    )
    op.create_index(
        "ix_peer_corpus_snap_target",
        "profile_peer_fact_claims",
        ["corpus_id", "snapshot_id", "target_id"],
    )
    op.create_index(
        "ix_peer_corpus_run_state", "profile_peer_fact_claims", ["corpus_id", "run_id", "state"]
    )

    op.create_table(
        "profile_fact_reconciliation_links",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("target_id", sa.String(36), nullable=False),
        sa.Column("domain", sa.String(24), nullable=False),
        sa.Column("slot", sa.String(40), nullable=False),
        sa.Column("thing_norm", sa.String(240), nullable=False),
        sa.Column("state", sa.String(40), nullable=False),
        sa.Column("self_claim_ids", sa.JSON(), nullable=True),
        sa.Column("peer_claim_ids", sa.JSON(), nullable=True),
        sa.Column("independent_peer_sources", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "run_id",
            "target_id",
            "domain",
            "slot",
            "thing_norm",
            "state",
            name="uq_recon_target_slot_state",
        ),
    )

    op.create_table(
        "profile_alias_bindings",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("surface_nfc", sa.String(240), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("evidence_message_ids", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
    )
    op.create_index(
        "ix_alias_corpus_snap_surface",
        "profile_alias_bindings",
        ["corpus_id", "snapshot_id", "surface_nfc"],
    )

    op.create_table(
        "corpus_visibility_policy",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("domains_visible", sa.JSON(), nullable=False),
        sa.Column("public_safe_view", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("hours_visible", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("local_schema_extract", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("corpus_id", name="uq_corpus_visibility_policy_corpus"),
    )

    op.create_table(
        "profile_community_attributes",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("measure", sa.String(40), nullable=False),
        sa.Column("period", sa.String(16), nullable=False),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("low", sa.Float(), nullable=True),
        sa.Column("high", sa.Float(), nullable=True),
        sa.Column("cases", sa.Integer(), nullable=True),
        sa.Column("days", sa.Integer(), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=True),
        sa.Column("counter", sa.JSON(), nullable=True),
        sa.Column("about_participant_id", sa.String(36), nullable=True),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["about_participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "run_id",
            "participant_id",
            "measure",
            "period",
            "about_participant_id",
            name="uq_attr_run_person_measure_period_about",
        ),
    )
    op.create_index(
        "ix_attr_corpus_snap_person",
        "profile_community_attributes",
        ["corpus_id", "snapshot_id", "participant_id"],
    )

    op.create_table(
        "profile_fact_reviews",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("claim_table", sa.String(8), nullable=False),
        sa.Column("claim_id", sa.String(36), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
    )


def downgrade() -> None:
    op.drop_table("profile_fact_reviews")
    op.drop_index("ix_attr_corpus_snap_person", table_name="profile_community_attributes")
    op.drop_table("profile_community_attributes")
    op.drop_table("corpus_visibility_policy")
    op.drop_index("ix_alias_corpus_snap_surface", table_name="profile_alias_bindings")
    op.drop_table("profile_alias_bindings")
    op.drop_table("profile_fact_reconciliation_links")
    op.drop_index("ix_peer_corpus_run_state", table_name="profile_peer_fact_claims")
    op.drop_index("ix_peer_corpus_snap_target", table_name="profile_peer_fact_claims")
    op.drop_table("profile_peer_fact_claims")
    op.drop_index("ix_self_corpus_run_state", table_name="profile_self_fact_claims")
    op.drop_index("ix_self_corpus_snap_target", table_name="profile_self_fact_claims")
    op.drop_table("profile_self_fact_claims")
    op.drop_table("profile_fact_runs")
