"""add shared evidence sets, comparisons, interpretations and saved investigations

Revision ID: c8d9e0f1a2b3
Revises: b7c8d9e0f1a2
Create Date: 2026-12-20 15:20:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c8d9e0f1a2b3"
down_revision: str | None = "b7c8d9e0f1a2"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "evidence_sets",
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
        sa.Column("snapshot_manifest_hash", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("selection_provenance", sa.JSON(), nullable=False),
        sa.Column("items", sa.JSON(), nullable=False),
        sa.Column("consumed_dependencies", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
    )
    op.create_index("ix_evidence_sets_corpus_id", "evidence_sets", ["corpus_id"])
    op.create_index("ix_evidence_sets_snapshot_id", "evidence_sets", ["snapshot_id"])
    op.create_index(
        "ix_evidence_sets_snapshot_manifest_hash",
        "evidence_sets",
        ["snapshot_manifest_hash"],
    )
    op.create_index("ix_evidence_sets_content_hash", "evidence_sets", ["content_hash"])

    op.create_table(
        "comparison_artifacts",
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
        sa.Column(
            "evidence_set_id",
            sa.String(length=36),
            sa.ForeignKey("evidence_sets.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("question", sa.String(length=500), nullable=False),
        sa.Column("comparison_kind", sa.String(length=32), nullable=False),
        sa.Column("unit", sa.String(length=80), nullable=False),
        sa.Column("slices", sa.JSON(), nullable=False),
        sa.Column("computed_result", sa.JSON(), nullable=False),
        sa.Column("limitations", sa.JSON(), nullable=False),
        sa.Column("consumed_dependencies", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
    )
    op.create_index("ix_comparison_artifacts_corpus_id", "comparison_artifacts", ["corpus_id"])
    op.create_index("ix_comparison_artifacts_snapshot_id", "comparison_artifacts", ["snapshot_id"])
    op.create_index(
        "ix_comparison_artifacts_evidence_set_id",
        "comparison_artifacts",
        ["evidence_set_id"],
    )
    op.create_index(
        "ix_comparison_artifacts_comparison_kind",
        "comparison_artifacts",
        ["comparison_kind"],
    )
    op.create_index(
        "ix_comparison_artifacts_content_hash",
        "comparison_artifacts",
        ["content_hash"],
    )

    op.create_table(
        "interpretation_revisions",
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
        sa.Column("interpretation_key", sa.String(length=80), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "predecessor_id",
            sa.String(length=36),
            sa.ForeignKey("interpretation_revisions.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "evidence_set_id",
            sa.String(length=36),
            sa.ForeignKey("evidence_sets.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "comparison_id",
            sa.String(length=36),
            sa.ForeignKey("comparison_artifacts.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("lens", sa.String(length=32), nullable=False),
        sa.Column("subject_type", sa.String(length=32), nullable=False),
        sa.Column("subject_id", sa.String(length=80), nullable=True),
        sa.Column("claim", sa.Text(), nullable=False),
        sa.Column("scope_statement", sa.Text(), nullable=False),
        sa.Column("alternative_explanation", sa.Text(), nullable=False),
        sa.Column("next_question", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("producer_kind", sa.String(length=32), nullable=False),
        sa.Column("reviewer", sa.String(length=120), nullable=False),
        sa.Column("idempotency_key", sa.String(length=120), nullable=True),
        sa.Column("consumed_dependencies", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.UniqueConstraint(
            "corpus_id",
            "interpretation_key",
            "version",
            name="uq_interp_rev_corpus_key_version",
        ),
        sa.UniqueConstraint(
            "corpus_id",
            "predecessor_id",
            name="uq_interp_rev_single_successor",
        ),
        sa.UniqueConstraint(
            "corpus_id",
            "idempotency_key",
            name="uq_interp_rev_corpus_idempotency",
        ),
    )
    op.create_index(
        "ix_interpretation_revisions_corpus_id", "interpretation_revisions", ["corpus_id"]
    )
    op.create_index(
        "ix_interpretation_revisions_snapshot_id", "interpretation_revisions", ["snapshot_id"]
    )
    op.create_index(
        "ix_interpretation_revisions_interpretation_key",
        "interpretation_revisions",
        ["interpretation_key"],
    )
    op.create_index(
        "ix_interpretation_revisions_predecessor_id",
        "interpretation_revisions",
        ["predecessor_id"],
    )
    op.create_index(
        "ix_interpretation_revisions_evidence_set_id",
        "interpretation_revisions",
        ["evidence_set_id"],
    )
    op.create_index(
        "ix_interpretation_revisions_comparison_id",
        "interpretation_revisions",
        ["comparison_id"],
    )
    op.create_index("ix_interpretation_revisions_lens", "interpretation_revisions", ["lens"])
    op.create_index(
        "ix_interpretation_revisions_subject_type",
        "interpretation_revisions",
        ["subject_type"],
    )
    op.create_index(
        "ix_interpretation_revisions_subject_id",
        "interpretation_revisions",
        ["subject_id"],
    )
    op.create_index("ix_interpretation_revisions_status", "interpretation_revisions", ["status"])
    op.create_index(
        "ix_interpretation_revisions_content_hash",
        "interpretation_revisions",
        ["content_hash"],
    )

    op.create_table(
        "interpretation_placements",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "corpus_id",
            sa.String(length=36),
            sa.ForeignKey("corpora.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("interpretation_key", sa.String(length=80), nullable=False),
        sa.Column("view_type", sa.String(length=32), nullable=False),
        sa.Column("subject_key", sa.String(length=80), nullable=False),
        sa.Column("subject_id", sa.String(length=80), nullable=True),
        sa.Column("lens", sa.String(length=32), nullable=False),
        sa.Column(
            "active_revision_id",
            sa.String(length=36),
            sa.ForeignKey("interpretation_revisions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("live_status", sa.String(length=32), nullable=False),
        sa.Column("invalidation_reason", sa.Text(), nullable=True),
        sa.Column("invalidated_by_event_id", sa.String(length=36), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "corpus_id",
            "interpretation_key",
            "view_type",
            "subject_key",
            "lens",
            name="uq_interp_placement_slot",
        ),
    )
    op.create_index(
        "ix_interpretation_placements_corpus_id", "interpretation_placements", ["corpus_id"]
    )
    op.create_index(
        "ix_interpretation_placements_interpretation_key",
        "interpretation_placements",
        ["interpretation_key"],
    )
    op.create_index(
        "ix_interpretation_placements_view_type", "interpretation_placements", ["view_type"]
    )
    op.create_index(
        "ix_interpretation_placements_subject_key", "interpretation_placements", ["subject_key"]
    )
    op.create_index(
        "ix_interpretation_placements_subject_id", "interpretation_placements", ["subject_id"]
    )
    op.create_index("ix_interpretation_placements_lens", "interpretation_placements", ["lens"])
    op.create_index(
        "ix_interpretation_placements_active_revision_id",
        "interpretation_placements",
        ["active_revision_id"],
    )
    op.create_index(
        "ix_interpretation_placements_live_status", "interpretation_placements", ["live_status"]
    )

    op.create_table(
        "interpretation_challenges",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "corpus_id",
            sa.String(length=36),
            sa.ForeignKey("corpora.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "interpretation_revision_id",
            sa.String(length=36),
            sa.ForeignKey("interpretation_revisions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column(
            "contrary_evidence_set_id",
            sa.String(length=36),
            sa.ForeignKey("evidence_sets.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("next_question", sa.Text(), nullable=False),
        sa.Column("reviewer", sa.String(length=120), nullable=False),
        sa.Column(
            "resulting_revision_id",
            sa.String(length=36),
            sa.ForeignKey("interpretation_revisions.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("idempotency_key", sa.String(length=120), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.UniqueConstraint(
            "corpus_id",
            "idempotency_key",
            name="uq_interp_challenge_corpus_idempotency",
        ),
    )
    op.create_index(
        "ix_interpretation_challenges_corpus_id", "interpretation_challenges", ["corpus_id"]
    )
    op.create_index(
        "ix_interpretation_challenges_interpretation_revision_id",
        "interpretation_challenges",
        ["interpretation_revision_id"],
    )
    op.create_index(
        "ix_interpretation_challenges_outcome", "interpretation_challenges", ["outcome"]
    )
    op.create_index(
        "ix_interpretation_challenges_contrary_evidence_set_id",
        "interpretation_challenges",
        ["contrary_evidence_set_id"],
    )
    op.create_index(
        "ix_interpretation_challenges_resulting_revision_id",
        "interpretation_challenges",
        ["resulting_revision_id"],
    )
    op.create_index(
        "ix_interpretation_challenges_content_hash",
        "interpretation_challenges",
        ["content_hash"],
    )

    op.create_table(
        "dependency_invalidations",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "corpus_id",
            sa.String(length=36),
            sa.ForeignKey("corpora.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("dependency_type", sa.String(length=40), nullable=False),
        sa.Column("dependency_key", sa.String(length=160), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("previous_version_hash", sa.String(length=64), nullable=False),
        sa.Column("new_version_hash", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("affected_placement_count", sa.Integer(), nullable=False),
        sa.Column("actor", sa.String(length=120), nullable=False),
        sa.Column("idempotency_key", sa.String(length=120), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.UniqueConstraint(
            "corpus_id",
            "dependency_type",
            "dependency_key",
            "sequence",
            name="uq_dep_invalidation_key_sequence",
        ),
        sa.UniqueConstraint(
            "corpus_id",
            "idempotency_key",
            name="uq_dep_invalidation_corpus_idempotency",
        ),
    )
    op.create_index(
        "ix_dependency_invalidations_corpus_id", "dependency_invalidations", ["corpus_id"]
    )
    op.create_index(
        "ix_dependency_invalidations_dependency_type",
        "dependency_invalidations",
        ["dependency_type"],
    )
    op.create_index(
        "ix_dependency_invalidations_dependency_key",
        "dependency_invalidations",
        ["dependency_key"],
    )
    op.create_index(
        "ix_dependency_invalidations_content_hash",
        "dependency_invalidations",
        ["content_hash"],
    )

    op.create_table(
        "saved_investigations",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "corpus_id",
            sa.String(length=36),
            sa.ForeignKey("corpora.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("scope", sa.JSON(), nullable=False),
        sa.Column(
            "pinned_snapshot_id",
            sa.String(length=36),
            sa.ForeignKey("corpus_snapshots.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("pinned_interpretation_revision_ids", sa.JSON(), nullable=False),
        sa.Column("pinned_evidence_set_ids", sa.JSON(), nullable=False),
        sa.Column("pinned_comparison_ids", sa.JSON(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=120), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.UniqueConstraint(
            "corpus_id",
            "idempotency_key",
            name="uq_saved_inv_corpus_idempotency",
        ),
    )
    op.create_index("ix_saved_investigations_corpus_id", "saved_investigations", ["corpus_id"])
    op.create_index(
        "ix_saved_investigations_pinned_snapshot_id",
        "saved_investigations",
        ["pinned_snapshot_id"],
    )
    op.create_index(
        "ix_saved_investigations_content_hash",
        "saved_investigations",
        ["content_hash"],
    )


def downgrade() -> None:
    op.drop_table("saved_investigations")
    op.drop_table("dependency_invalidations")
    op.drop_table("interpretation_challenges")
    op.drop_table("interpretation_placements")
    op.drop_table("interpretation_revisions")
    op.drop_table("comparison_artifacts")
    op.drop_table("evidence_sets")
