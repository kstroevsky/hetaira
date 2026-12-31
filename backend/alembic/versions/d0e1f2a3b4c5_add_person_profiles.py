"""add person profile tables

Revision ID: d0e1f2a3b4c5
Revises: a4b5c6d7e8f9
Create Date: 2026-12-31 16:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d0e1f2a3b4c5"
down_revision: str | None = "a4b5c6d7e8f9"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "person_message_facts",
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("message_id", sa.String(36), nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("rules_version", sa.String(40), nullable=False),
        sa.Column("day", sa.Integer(), nullable=False),
        sa.Column("own_words", sa.Integer(), nullable=False),
        sa.Column("forwarded", sa.Boolean(), nullable=False),
        sa.Column("kinds", sa.Integer(), nullable=False),
        sa.Column("talk_id", sa.String(36), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("snapshot_id", "message_id"),
    )
    op.create_index("ix_pmf_corpus_snap", "person_message_facts", ["corpus_id", "snapshot_id"])

    op.create_table(
        "person_profile_runs",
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
    op.create_index("ix_ppr_corpus_snap", "person_profile_runs", ["corpus_id", "snapshot_id"])

    op.create_table(
        "person_measures",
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
        sa.Column("reliability", sa.Float(), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("word", sa.String(8), nullable=True),
        sa.Column("group_median", sa.Float(), nullable=True),
        sa.Column("group_q1", sa.Float(), nullable=True),
        sa.Column("group_q3", sa.Float(), nullable=True),
        sa.Column("group_people", sa.Integer(), nullable=True),
        sa.Column("differs", sa.Boolean(), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=True),
        sa.Column("counter", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "run_id",
            "participant_id",
            "measure",
            "period",
            name="uq_person_measures_run_person_measure_period",
        ),
    )
    op.create_index(
        "ix_pm_corpus_snap_person",
        "person_measures",
        ["corpus_id", "snapshot_id", "participant_id"],
    )

    op.create_table(
        "person_findings",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("about_participant_id", sa.String(36), nullable=True),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("subject_key", sa.String(120), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=True),
        sa.Column("counter", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["about_participant_id"], ["participants.id"], ondelete="CASCADE"),
    )

    op.create_table(
        "person_profile_settings",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("profile_off", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("local_portrait_llm", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "corpus_id", "participant_id", name="uq_person_profile_settings_corpus_person"
        ),
    )

    op.create_table(
        "person_corrections",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("subject_key", sa.String(120), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("made_by", sa.String(40), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
    )

    op.create_table(
        "portrait_trials",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("with_topics", sa.Boolean(), nullable=False),
        sa.Column("candidates", sa.JSON(), nullable=True),
        sa.Column("chosen_id", sa.String(36), nullable=True),
        sa.Column("correct", sa.Boolean(), nullable=True),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
    )


def downgrade() -> None:
    op.drop_table("portrait_trials")
    op.drop_table("person_corrections")
    op.drop_table("person_profile_settings")
    op.drop_table("person_findings")
    op.drop_index("ix_pm_corpus_snap_person", table_name="person_measures")
    op.drop_table("person_measures")
    op.drop_index("ix_ppr_corpus_snap", table_name="person_profile_runs")
    op.drop_table("person_profile_runs")
    op.drop_index("ix_pmf_corpus_snap", table_name="person_message_facts")
    op.drop_table("person_message_facts")
