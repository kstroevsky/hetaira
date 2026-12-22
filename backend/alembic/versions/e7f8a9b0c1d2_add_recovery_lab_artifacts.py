"""add recovery laboratory artifacts

Revision ID: e7f8a9b0c1d2
Revises: c1d2e3f4a5b6
Create Date: 2026-09-27 06:45:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e7f8a9b0c1d2"
down_revision: str | None = "c1d2e3f4a5b6"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "simulation_scenarios",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("corpus_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("scenario_key", sa.String(length=160), nullable=False),
        sa.Column("scenario_version", sa.String(length=40), nullable=False),
        sa.Column("engine", sa.String(length=80), nullable=False),
        sa.Column("manifest_role", sa.String(length=32), nullable=False),
        sa.Column("dgp_parameters", sa.JSON(), nullable=False),
        sa.Column("observation_process", sa.JSON(), nullable=False),
        sa.Column("seed_schedule", sa.JSON(), nullable=False),
        sa.Column("repetitions", sa.Integer(), nullable=False),
        sa.Column("estimator_configuration", sa.JSON(), nullable=False),
        sa.Column("truth", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "scenario_key",
            "scenario_version",
            "manifest_role",
            name="uq_simulation_scenario_manifest",
        ),
    )
    for column in ("corpus_id", "snapshot_id", "scenario_key", "engine", "manifest_role"):
        op.create_index(
            op.f(f"ix_simulation_scenarios_{column}"),
            "simulation_scenarios",
            [column],
        )
    op.create_index(
        op.f("ix_simulation_scenarios_content_hash"),
        "simulation_scenarios",
        ["content_hash"],
        unique=True,
    )

    op.create_table(
        "simulation_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("corpus_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("scenario_id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("laboratory_version", sa.String(length=40), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("results", sa.JSON(), nullable=False),
        sa.Column("computational_cost", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["scenario_id"], ["simulation_scenarios.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "scenario_id",
            "laboratory_version",
            name="uq_simulation_run_scenario_laboratory",
        ),
    )
    for column in ("corpus_id", "snapshot_id", "scenario_id", "analysis_run_id"):
        op.create_index(
            op.f(f"ix_simulation_runs_{column}"),
            "simulation_runs",
            [column],
            unique=column == "analysis_run_id",
        )
    op.create_index(
        op.f("ix_simulation_runs_fingerprint"),
        "simulation_runs",
        ["fingerprint"],
        unique=True,
    )
    op.create_index(
        op.f("ix_simulation_runs_content_hash"),
        "simulation_runs",
        ["content_hash"],
        unique=True,
    )

    op.create_table(
        "recovery_reports",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("corpus_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("report_kind", sa.String(length=40), nullable=False),
        sa.Column("report_version", sa.String(length=40), nullable=False),
        sa.Column("engine", sa.String(length=80), nullable=False),
        sa.Column("manifest_role", sa.String(length=32), nullable=False),
        sa.Column("simulation_run_ids", sa.JSON(), nullable=False),
        sa.Column("source_report_ids", sa.JSON(), nullable=False),
        sa.Column("metrics", sa.JSON(), nullable=False),
        sa.Column("eligibility_observations", sa.JSON(), nullable=False),
        sa.Column("recovery_tolerances", sa.JSON(), nullable=False),
        sa.Column("sample_eligibility_rules", sa.JSON(), nullable=False),
        sa.Column("contract_evaluation", sa.JSON(), nullable=False),
        sa.Column("evidence_status", sa.String(length=64), nullable=False),
        sa.Column("interpretation_scope", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in (
        "corpus_id",
        "snapshot_id",
        "analysis_run_id",
        "report_kind",
        "engine",
        "manifest_role",
        "evidence_status",
    ):
        op.create_index(
            op.f(f"ix_recovery_reports_{column}"),
            "recovery_reports",
            [column],
        )
    op.create_index(
        op.f("ix_recovery_reports_content_hash"),
        "recovery_reports",
        ["content_hash"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("recovery_reports")
    op.drop_table("simulation_runs")
    op.drop_table("simulation_scenarios")
