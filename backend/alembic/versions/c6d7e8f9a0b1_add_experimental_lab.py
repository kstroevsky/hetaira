"""add experimental lab

Revision ID: c6d7e8f9a0b1
Revises: d6e7f8a9b0c1
Create Date: 2026-12-31 16:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c6d7e8f9a0b1"
down_revision: str | None = "d6e7f8a9b0c1"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "experimental_lab_settings",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("lab_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("clinical_signals", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("cognitive_complexity", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("sensitivity_triggers", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("comparative_rankings", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("csd_patterns", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("bradley_terry", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("cutler_breiman", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("signed_balance", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("consent_text_version", sa.String(40), nullable=True),
        sa.Column("consented_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("corpus_id", name="uq_experimental_lab_settings_corpus"),
    )

    op.create_table(
        "experimental_lab_runs",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("rules_version", sa.String(40), nullable=False),
        sa.Column("config_hash", sa.String(64), nullable=False),
        sa.Column("submodules", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(40), nullable=True),
        sa.Column("summary", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
    )

    op.create_table(
        "lab_message_facts",
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("message_id", sa.String(36), nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("conversation_id", sa.String(36), nullable=False),
        sa.Column("activity_day", sa.Integer(), nullable=False),
        sa.Column("own_words", sa.Integer(), nullable=False),
        sa.Column("absolutist_hits", sa.Integer(), nullable=False),
        sa.Column("i_talk_hits", sa.Integer(), nullable=False),
        sa.Column("emotion_lemma_count", sa.Integer(), nullable=False),
        sa.Column("hour_local", sa.Integer(), nullable=True),
        sa.Column("rules_version", sa.String(40), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("snapshot_id", "message_id"),
    )
    op.create_index("ix_lmf_corpus_snap", "lab_message_facts", ["corpus_id", "snapshot_id"])

    op.create_table(
        "lab_clinical_windows",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("signal_key", sa.String(40), nullable=False),
        sa.Column("window_start_day", sa.Integer(), nullable=False),
        sa.Column("window_end_day", sa.Integer(), nullable=False),
        sa.Column("baseline_median", sa.Float(), nullable=True),
        sa.Column("window_median", sa.Float(), nullable=True),
        sa.Column("mad", sa.Float(), nullable=True),
        sa.Column("effect", sa.Float(), nullable=True),
        sa.Column("boot_low", sa.Float(), nullable=True),
        sa.Column("boot_high", sa.Float(), nullable=True),
        sa.Column("days_baseline", sa.Integer(), nullable=True),
        sa.Column("days_window", sa.Integer(), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("competing", sa.JSON(), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "run_id",
            "participant_id",
            "signal_key",
            "window_start_day",
            name="uq_lab_clinical_window",
        ),
    )
    op.create_index(
        "ix_lcw_corpus_snap_person",
        "lab_clinical_windows",
        ["corpus_id", "snapshot_id", "participant_id"],
    )

    op.create_table(
        "lab_cognitive_indicators",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("register", sa.String(16), nullable=False),
        sa.Column("indicator_key", sa.String(40), nullable=False),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("boot_low", sa.Float(), nullable=True),
        sa.Column("boot_high", sa.Float(), nullable=True),
        sa.Column("days", sa.Integer(), nullable=True),
        sa.Column("turns", sa.Integer(), nullable=True),
        sa.Column("tokens", sa.Integer(), nullable=True),
        sa.Column("coverage", sa.Float(), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "run_id", "participant_id", "register", "indicator_key", name="uq_lab_cognitive"
        ),
    )

    op.create_table(
        "lab_sensitivity_rows",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("condition_kind", sa.String(24), nullable=False),
        sa.Column("condition_key", sa.String(120), nullable=False),
        sa.Column("shift_key", sa.String(40), nullable=False),
        sa.Column("observed_delta", sa.Float(), nullable=True),
        sa.Column("p_raw", sa.Float(), nullable=True),
        sa.Column("p_adj", sa.Float(), nullable=True),
        sa.Column("days_conditioned", sa.Integer(), nullable=True),
        sa.Column("days_unconditioned", sa.Integer(), nullable=True),
        sa.Column("boot_low", sa.Float(), nullable=True),
        sa.Column("boot_high", sa.Float(), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("competing", sa.JSON(), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "run_id",
            "participant_id",
            "condition_kind",
            "condition_key",
            "shift_key",
            name="uq_lab_sensitivity",
        ),
    )

    op.create_table(
        "lab_rank_estimates",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("archetype_key", sa.String(40), nullable=False),
        sa.Column("n_days", sa.Integer(), nullable=False),
        sa.Column("raw_rate", sa.Float(), nullable=True),
        sa.Column("shrunk_theta", sa.Float(), nullable=True),
        sa.Column("shrink_weight", sa.Float(), nullable=True),
        sa.Column("sucra", sa.Float(), nullable=True),
        sa.Column("rank_ci_low", sa.Float(), nullable=True),
        sa.Column("rank_ci_high", sa.Float(), nullable=True),
        sa.Column("tier", sa.String(16), nullable=True),
        sa.Column("p_top3", sa.Float(), nullable=True),
        sa.Column("rankogram", sa.JSON(), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("run_id", "participant_id", "archetype_key", name="uq_lab_rank"),
    )


def downgrade() -> None:
    op.drop_table("lab_rank_estimates")
    op.drop_table("lab_sensitivity_rows")
    op.drop_table("lab_cognitive_indicators")
    op.drop_index("ix_lcw_corpus_snap_person", table_name="lab_clinical_windows")
    op.drop_table("lab_clinical_windows")
    op.drop_index("ix_lmf_corpus_snap", table_name="lab_message_facts")
    op.drop_table("lab_message_facts")
    op.drop_table("experimental_lab_runs")
    op.drop_table("experimental_lab_settings")
