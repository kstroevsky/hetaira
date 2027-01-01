"""add experimental frontier lab

Revision ID: d1e2f3a4b5c6
Revises: c9d0e1f2a3b5
Create Date: 2026-12-31 16:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d1e2f3a4b5c6"
down_revision: str | None = "c9d0e1f2a3b5"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "lab_csd_windows",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("signal_key", sa.String(40), nullable=False),
        sa.Column("window_start_day", sa.Integer(), nullable=False),
        sa.Column("window_end_day", sa.Integer(), nullable=False),
        sa.Column("var_base", sa.Float(), nullable=True),
        sa.Column("var_window", sa.Float(), nullable=True),
        sa.Column("acf_base", sa.Float(), nullable=True),
        sa.Column("acf_window", sa.Float(), nullable=True),
        sa.Column("boot_low", sa.Float(), nullable=True),
        sa.Column("boot_high", sa.Float(), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("competing", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "run_id", "participant_id", "signal_key", "window_start_day", name="uq_lcsw"
        ),
    )
    op.create_index(
        "ix_lcsw_corpus_snap", "lab_csd_windows", ["corpus_id", "snapshot_id", "participant_id"]
    )

    op.create_table(
        "lab_bt_scores",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("board_key", sa.String(32), nullable=False),
        sa.Column("pi", sa.Float(), nullable=True),
        sa.Column("rank_low", sa.Float(), nullable=True),
        sa.Column("rank_high", sa.Float(), nullable=True),
        sa.Column("n_comparisons", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("run_id", "participant_id", "board_key", name="uq_lbts"),
    )
    op.create_index(
        "ix_lbts_corpus_snap", "lab_bt_scores", ["corpus_id", "snapshot_id", "participant_id"]
    )

    op.create_table(
        "lab_archetypes",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("archetype_index", sa.Integer(), nullable=False),
        sa.Column("label_ru", sa.String(120), nullable=False),
        sa.Column("feature_loadings", sa.JSON(), nullable=False),
        sa.Column("stability", sa.Float(), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("run_id", "archetype_index", name="uq_la"),
    )
    op.create_index("ix_la_corpus_snap", "lab_archetypes", ["corpus_id", "snapshot_id", "run_id"])

    op.create_table(
        "lab_archetype_weights",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("archetype_index", sa.Integer(), nullable=False),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("run_id", "participant_id", "archetype_index", name="uq_law"),
    )
    op.create_index(
        "ix_law_corpus_snap",
        "lab_archetype_weights",
        ["corpus_id", "snapshot_id", "participant_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_law_corpus_snap", table_name="lab_archetype_weights")
    op.drop_table("lab_archetype_weights")
    op.drop_index("ix_la_corpus_snap", table_name="lab_archetypes")
    op.drop_table("lab_archetypes")
    op.drop_index("ix_lbts_corpus_snap", table_name="lab_bt_scores")
    op.drop_table("lab_bt_scores")
    op.drop_index("ix_lcsw_corpus_snap", table_name="lab_csd_windows")
    op.drop_table("lab_csd_windows")
