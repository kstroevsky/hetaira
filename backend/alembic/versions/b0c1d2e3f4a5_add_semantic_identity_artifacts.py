"""add semantic identity artifacts

Revision ID: b0c1d2e3f4a5
Revises: a9b0c1d2e3f4
Create Date: 2026-09-27 08:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b0c1d2e3f4a5"
down_revision: str | None = "a9b0c1d2e3f4"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "concept_mentions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("source_annotation_id", sa.String(length=36), nullable=True),
        sa.Column("message_id", sa.String(length=36), nullable=False),
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("start_codepoint", sa.Integer(), nullable=False),
        sa.Column("end_codepoint", sa.Integer(), nullable=False),
        sa.Column("exact_text", sa.Text(), nullable=False),
        sa.Column("exact_text_hash", sa.String(length=64), nullable=False),
        sa.Column("normalized_text", sa.Text(), nullable=False),
        sa.Column("mention_kind", sa.String(length=40), nullable=False),
        sa.Column("language", sa.String(length=16), nullable=False),
        sa.Column("producer", sa.String(length=160), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["run_id"], ["analysis_runs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_annotation_id"], ["annotations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in (
        "snapshot_id",
        "run_id",
        "source_annotation_id",
        "message_id",
        "revision_id",
        "exact_text_hash",
        "mention_kind",
    ):
        op.create_index(op.f(f"ix_concept_mentions_{column}"), "concept_mentions", [column])
    op.create_index(
        op.f("ix_concept_mentions_content_hash"),
        "concept_mentions",
        ["content_hash"],
        unique=True,
    )

    op.create_table(
        "semantic_identity_candidates",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("source_scope", sa.String(length=32), nullable=False),
        sa.Column("source_id", sa.String(length=36), nullable=False),
        sa.Column("target_scope", sa.String(length=32), nullable=False),
        sa.Column("target_id", sa.String(length=36), nullable=False),
        sa.Column("lexical_signal", sa.JSON(), nullable=False),
        sa.Column("lemma_signal", sa.JSON(), nullable=False),
        sa.Column("entity_signal", sa.JSON(), nullable=False),
        sa.Column("srl_signal", sa.JSON(), nullable=False),
        sa.Column("encoder_signal", sa.JSON(), nullable=False),
        sa.Column("raw_similarity", sa.Float(), nullable=True),
        sa.Column("calibrated_probability", sa.Float(), nullable=True),
        sa.Column("score_semantics", sa.String(length=120), nullable=False),
        sa.Column("candidate_state", sa.String(length=32), nullable=False),
        sa.Column("alternatives", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["analysis_runs.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "run_id",
            "source_scope",
            "source_id",
            "target_scope",
            "target_id",
            name="uq_semantic_identity_candidate_pair",
        ),
    )
    for column in ("run_id", "source_scope", "source_id", "target_scope", "target_id"):
        op.create_index(
            op.f(f"ix_semantic_identity_candidates_{column}"),
            "semantic_identity_candidates",
            [column],
        )
    op.create_index(
        op.f("ix_semantic_identity_candidates_content_hash"),
        "semantic_identity_candidates",
        ["content_hash"],
        unique=True,
    )

    op.create_table(
        "semantic_identity_reviews",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("candidate_id", sa.String(length=36), nullable=False),
        sa.Column("review_sequence", sa.Integer(), nullable=False),
        sa.Column("reviewer", sa.String(length=240), nullable=False),
        sa.Column("decision", sa.String(length=24), nullable=False),
        sa.Column("relation_type", sa.String(length=40), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["candidate_id"], ["semantic_identity_candidates.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "candidate_id", "review_sequence", name="uq_semantic_identity_review_sequence"
        ),
    )
    for column in ("candidate_id", "decision", "relation_type"):
        op.create_index(
            op.f(f"ix_semantic_identity_reviews_{column}"),
            "semantic_identity_reviews",
            [column],
        )
    op.create_index(
        op.f("ix_semantic_identity_reviews_content_hash"),
        "semantic_identity_reviews",
        ["content_hash"],
        unique=True,
    )

    for table_name in ("concept_clusters", "proposition_clusters"):
        op.create_table(
            table_name,
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("run_id", sa.String(length=36), nullable=False),
            sa.Column("cluster_key", sa.String(length=64), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("predecessor_ids", sa.JSON(), nullable=False),
            sa.Column("decision_type", sa.String(length=24), nullable=False),
            sa.Column("identity_level", sa.String(length=48), nullable=False),
            sa.Column("identity_key_version", sa.String(length=64), nullable=False),
            sa.Column("validation_status", sa.String(length=32), nullable=False),
            sa.Column("validation_evidence", sa.JSON(), nullable=False),
            sa.Column("status", sa.String(length=24), nullable=False),
            sa.Column("content_hash", sa.String(length=64), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["run_id"], ["analysis_runs.id"], ondelete="RESTRICT"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "cluster_key",
                "version",
                name=(
                    "uq_concept_cluster_version"
                    if table_name == "concept_clusters"
                    else "uq_proposition_cluster_version"
                ),
            ),
        )
        for column in ("run_id", "cluster_key", "identity_level", "status"):
            op.create_index(op.f(f"ix_{table_name}_{column}"), table_name, [column])
        op.create_index(
            op.f(f"ix_{table_name}_content_hash"), table_name, ["content_hash"], unique=True
        )

    op.create_table(
        "concept_cluster_memberships",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("cluster_id", sa.String(length=36), nullable=False),
        sa.Column("mention_id", sa.String(length=36), nullable=False),
        sa.Column("membership_basis", sa.String(length=48), nullable=False),
        sa.Column("exact_identity_key", sa.String(length=64), nullable=True),
        sa.Column("review_id", sa.String(length=36), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["cluster_id"], ["concept_clusters.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["mention_id"], ["concept_mentions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["review_id"], ["semantic_identity_reviews.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("cluster_id", "mention_id", name="uq_concept_cluster_membership"),
    )
    for column in ("cluster_id", "mention_id", "exact_identity_key", "review_id"):
        op.create_index(
            op.f(f"ix_concept_cluster_memberships_{column}"),
            "concept_cluster_memberships",
            [column],
        )
    op.create_index(
        op.f("ix_concept_cluster_memberships_content_hash"),
        "concept_cluster_memberships",
        ["content_hash"],
        unique=True,
    )

    op.create_table(
        "proposition_cluster_memberships",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("cluster_id", sa.String(length=36), nullable=False),
        sa.Column("proposition_id", sa.String(length=36), nullable=False),
        sa.Column("membership_basis", sa.String(length=48), nullable=False),
        sa.Column("exact_identity_key", sa.String(length=64), nullable=True),
        sa.Column("review_id", sa.String(length=36), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["cluster_id"], ["proposition_clusters.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["proposition_id"], ["proposition_mentions.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["review_id"], ["semantic_identity_reviews.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "cluster_id", "proposition_id", name="uq_proposition_cluster_membership"
        ),
    )
    for column in ("cluster_id", "proposition_id", "exact_identity_key", "review_id"):
        op.create_index(
            op.f(f"ix_proposition_cluster_memberships_{column}"),
            "proposition_cluster_memberships",
            [column],
        )
    op.create_index(
        op.f("ix_proposition_cluster_memberships_content_hash"),
        "proposition_cluster_memberships",
        ["content_hash"],
        unique=True,
    )

    op.create_table(
        "semantic_identity_relations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("source_scope", sa.String(length=32), nullable=False),
        sa.Column("source_id", sa.String(length=36), nullable=False),
        sa.Column("target_scope", sa.String(length=32), nullable=False),
        sa.Column("target_id", sa.String(length=36), nullable=False),
        sa.Column("relation_type", sa.String(length=40), nullable=False),
        sa.Column("identity_level", sa.String(length=48), nullable=False),
        sa.Column("review_id", sa.String(length=36), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["analysis_runs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["review_id"], ["semantic_identity_reviews.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in (
        "run_id",
        "source_scope",
        "source_id",
        "target_scope",
        "target_id",
        "relation_type",
        "review_id",
    ):
        op.create_index(
            op.f(f"ix_semantic_identity_relations_{column}"),
            "semantic_identity_relations",
            [column],
        )
    op.create_index(
        op.f("ix_semantic_identity_relations_content_hash"),
        "semantic_identity_relations",
        ["content_hash"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("semantic_identity_relations")
    op.drop_table("proposition_cluster_memberships")
    op.drop_table("concept_cluster_memberships")
    op.drop_table("proposition_clusters")
    op.drop_table("concept_clusters")
    op.drop_table("semantic_identity_reviews")
    op.drop_table("semantic_identity_candidates")
    op.drop_table("concept_mentions")
