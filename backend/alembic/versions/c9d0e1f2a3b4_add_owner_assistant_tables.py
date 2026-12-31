"""add owner assistant tables

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
Create Date: 2026-12-30 03:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c9d0e1f2a3b4"
down_revision: str | None = "b8c9d0e1f2a3"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def _times() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def _corpus() -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE")


def upgrade() -> None:
    op.create_table(
        "owner_profiles",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("corpus_id", sa.String(length=36), nullable=False),
        sa.Column("participant_id", sa.String(length=36), nullable=False),
        sa.Column("include_linked_accounts", sa.Boolean(), nullable=False),
        sa.Column("ignored_participant_ids", sa.JSON(), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        *_times(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("corpus_id"),
        _corpus(),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_owner_profiles_participant_id", "owner_profiles", ["participant_id"])

    op.create_table(
        "owner_goals",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("corpus_id", sa.String(length=36), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("text", sa.String(length=500), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        *_times(),
        sa.PrimaryKeyConstraint("id"),
        _corpus(),
    )
    op.create_index("ix_owner_goals_corpus_id", "owner_goals", ["corpus_id"])
    op.create_index(
        "uq_owner_goals_one_active",
        "owner_goals",
        ["corpus_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
        sqlite_where=sa.text("status = 'active'"),
    )

    op.create_table(
        "owner_steps",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("corpus_id", sa.String(length=36), nullable=False),
        sa.Column("goal_id", sa.String(length=36), nullable=False),
        sa.Column("week_start", sa.Date(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=True),
        sa.Column("if_text", sa.Text(), nullable=False),
        sa.Column("then_text", sa.Text(), nullable=False),
        sa.Column("reasons", sa.JSON(), nullable=False),
        sa.Column("candidates", sa.JSON(), nullable=False),
        sa.Column("chosen_participant_id", sa.String(length=36), nullable=True),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        *_times(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("goal_id", "week_start", "kind", name="uq_owner_steps_week_kind"),
        _corpus(),
        sa.ForeignKeyConstraint(["goal_id"], ["owner_goals.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["chosen_participant_id"], ["participants.id"], ondelete="SET NULL"
        ),
    )
    for column in ("corpus_id", "goal_id", "snapshot_id", "chosen_participant_id"):
        op.create_index(f"ix_owner_steps_{column}", "owner_steps", [column])


def downgrade() -> None:
    op.drop_table("owner_steps")
    op.drop_table("owner_goals")
    op.drop_table("owner_profiles")
