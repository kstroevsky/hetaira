"""add reference drift and split evaluation artifacts

Revision ID: e4f5a6b7c8d9
Revises: d3e4f5a6b7c8
Create Date: 2026-09-27 09:32:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e4f5a6b7c8d9"
down_revision: str | None = "d3e4f5a6b7c8"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "split_unit_policies",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("annotation_set_id", sa.String(length=36), nullable=False),
        sa.Column("task", sa.String(length=80), nullable=False),
        sa.Column("policy_version", sa.String(length=40), nullable=False),
        sa.Column("generalization_target", sa.Text(), nullable=False),
        sa.Column("independence_unit", sa.String(length=80), nullable=False),
        sa.Column("grouping_keys", sa.JSON(), nullable=False),
        sa.Column("connected_groups", sa.JSON(), nullable=False),
        sa.Column("group_to_split", sa.JSON(), nullable=False),
        sa.Column("source_versions", sa.JSON(), nullable=False),
        sa.Column("identity_versions", sa.JSON(), nullable=False),
        sa.Column("claim_scope", sa.String(length=120), nullable=False),
        sa.Column("limitation", sa.Text(), nullable=True),
        sa.Column("manifest_hash", sa.String(length=64), nullable=False),
        sa.Column("frozen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["annotation_set_id"], ["annotation_sets.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "annotation_set_id", "task", name="uq_split_unit_policy_annotation_set_task"
        ),
    )
    op.create_index(
        op.f("ix_split_unit_policies_annotation_set_id"),
        "split_unit_policies",
        ["annotation_set_id"],
    )
    op.create_index(op.f("ix_split_unit_policies_task"), "split_unit_policies", ["task"])
    op.create_index(
        op.f("ix_split_unit_policies_manifest_hash"),
        "split_unit_policies",
        ["manifest_hash"],
        unique=True,
    )

    op.create_table(
        "reference_drift_protocols",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("source_annotation_set_id", sa.String(length=36), nullable=False),
        sa.Column("repeat_annotation_set_id", sa.String(length=36), nullable=False),
        sa.Column("seed", sa.String(length=240), nullable=False),
        sa.Column("original_codebook_key", sa.String(length=120), nullable=False),
        sa.Column("original_codebook_version", sa.String(length=40), nullable=False),
        sa.Column("original_codebook_artifact_hash", sa.String(length=64), nullable=False),
        sa.Column("repeated_codebook_key", sa.String(length=120), nullable=False),
        sa.Column("repeated_codebook_version", sa.String(length=40), nullable=False),
        sa.Column("repeated_codebook_artifact_hash", sa.String(length=64), nullable=False),
        sa.Column("washout_period_seconds", sa.Integer(), nullable=False),
        sa.Column("cadence_seconds", sa.Integer(), nullable=False),
        sa.Column("first_repeat_after", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sentinel_manifest", sa.JSON(), nullable=False),
        sa.Column("manifest_hash", sa.String(length=64), nullable=False),
        sa.Column("frozen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["source_annotation_set_id"], ["annotation_sets.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["repeat_annotation_set_id"], ["annotation_sets.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("repeat_annotation_set_id"),
    )
    op.create_index(
        op.f("ix_reference_drift_protocols_source_annotation_set_id"),
        "reference_drift_protocols",
        ["source_annotation_set_id"],
    )
    op.create_index(
        op.f("ix_reference_drift_protocols_repeat_annotation_set_id"),
        "reference_drift_protocols",
        ["repeat_annotation_set_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_reference_drift_protocols_first_repeat_after"),
        "reference_drift_protocols",
        ["first_repeat_after"],
    )
    op.create_index(
        op.f("ix_reference_drift_protocols_manifest_hash"),
        "reference_drift_protocols",
        ["manifest_hash"],
        unique=True,
    )

    op.create_table(
        "reference_drift_checks",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("protocol_id", sa.String(length=36), nullable=False),
        sa.Column("original_judgment_id", sa.String(length=36), nullable=False),
        sa.Column("repeated_judgment_id", sa.String(length=36), nullable=True),
        sa.Column("washout_period_seconds", sa.Integer(), nullable=False),
        sa.Column("original_codebook_version", sa.String(length=160), nullable=False),
        sa.Column("repeated_codebook_version", sa.String(length=160), nullable=True),
        sa.Column("original_annotator_identity", sa.String(length=240), nullable=False),
        sa.Column("repeated_annotator_identity", sa.String(length=240), nullable=True),
        sa.Column("eligibility_status", sa.String(length=24), nullable=False),
        sa.Column("exact_match", sa.Boolean(), nullable=True),
        sa.Column("endpoint_match", sa.Boolean(), nullable=True),
        sa.Column("disagreement_reason", sa.Text(), nullable=True),
        sa.Column("repeated_submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["protocol_id"], ["reference_drift_protocols.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["original_judgment_id"], ["gold_task_judgments.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["repeated_judgment_id"], ["gold_task_judgments.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in (
        "protocol_id",
        "original_judgment_id",
        "repeated_judgment_id",
        "eligibility_status",
    ):
        op.create_index(
            op.f(f"ix_reference_drift_checks_{column}"),
            "reference_drift_checks",
            [column],
        )
    op.create_index(
        op.f("ix_reference_drift_checks_content_hash"),
        "reference_drift_checks",
        ["content_hash"],
        unique=True,
    )

    op.create_table(
        "chronological_evaluation_manifests",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("annotation_set_id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("evaluation_version", sa.String(length=40), nullable=False),
        sa.Column("split_policy_ids", sa.JSON(), nullable=False),
        sa.Column("producer_identity", sa.JSON(), nullable=False),
        sa.Column("producer_hash", sa.String(length=64), nullable=False),
        sa.Column("codebook_identity", sa.JSON(), nullable=False),
        sa.Column("slice_spec", sa.JSON(), nullable=False),
        sa.Column("minimum_support", sa.JSON(), nullable=False),
        sa.Column("operating_policy", sa.JSON(), nullable=False),
        sa.Column("manifest_hash", sa.String(length=64), nullable=False),
        sa.Column("frozen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["annotation_set_id"], ["annotation_sets.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_chronological_evaluation_manifests_annotation_set_id"),
        "chronological_evaluation_manifests",
        ["annotation_set_id"],
    )
    op.create_index(
        op.f("ix_chronological_evaluation_manifests_analysis_run_id"),
        "chronological_evaluation_manifests",
        ["analysis_run_id"],
    )
    op.create_index(
        op.f("ix_chronological_evaluation_manifests_producer_hash"),
        "chronological_evaluation_manifests",
        ["producer_hash"],
    )
    op.create_index(
        op.f("ix_chronological_evaluation_manifests_manifest_hash"),
        "chronological_evaluation_manifests",
        ["manifest_hash"],
        unique=True,
    )

    op.create_table(
        "chronological_evaluation_results",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("manifest_id", sa.String(length=36), nullable=False),
        sa.Column("report", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["manifest_id"], ["chronological_evaluation_manifests.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("manifest_id"),
    )
    op.create_index(
        op.f("ix_chronological_evaluation_results_manifest_id"),
        "chronological_evaluation_results",
        ["manifest_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_chronological_evaluation_results_content_hash"),
        "chronological_evaluation_results",
        ["content_hash"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("chronological_evaluation_results")
    op.drop_table("chronological_evaluation_manifests")
    op.drop_table("reference_drift_checks")
    op.drop_table("reference_drift_protocols")
    op.drop_table("split_unit_policies")
