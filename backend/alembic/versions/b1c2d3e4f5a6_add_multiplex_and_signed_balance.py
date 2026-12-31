"""add multiplex and signed balance

Revision ID: b1c2d3e4f5a6
Revises: a0b1c2d3e4f5
Create Date: 2026-12-31 16:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b1c2d3e4f5a6"
down_revision: str | None = "a0b1c2d3e4f5"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "multiplex_pair_edges",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("src_id", sa.String(36), nullable=False),
        sa.Column("dst_id", sa.String(36), nullable=False),
        sa.Column("layer", sa.String(16), nullable=False),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.Column("n_events", sa.Integer(), nullable=False),
        sa.Column("n_days", sa.Integer(), nullable=False),
        sa.Column("unresolved_mass", sa.Float(), nullable=False),
        sa.Column("sign", sa.Integer(), nullable=True),
        sa.Column("sign_basis", sa.String(16), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["src_id"], ["participants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["dst_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("run_id", "src_id", "dst_id", "layer", name="uq_mpe"),
    )
    op.create_index(
        "ix_mpe_corpus_snap",
        "multiplex_pair_edges",
        ["corpus_id", "snapshot_id", "src_id", "dst_id"],
    )
    op.create_index("ix_mpe_layer", "multiplex_pair_edges", ["corpus_id", "snapshot_id", "layer"])

    op.create_table(
        "multiplex_role_signatures",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("signature_key", sa.String(40), nullable=False),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("low", sa.Float(), nullable=True),
        sa.Column("high", sa.Float(), nullable=True),
        sa.Column("days", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=True),
        sa.Column("counter", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("run_id", "participant_id", "signature_key", name="uq_mrs"),
    )
    op.create_index(
        "ix_mrs_corpus_snap",
        "multiplex_role_signatures",
        ["corpus_id", "snapshot_id", "participant_id"],
    )

    op.create_table(
        "signed_triad_diagnostics",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("t_ppp", sa.Integer(), nullable=False),
        sa.Column("t_ppm", sa.Integer(), nullable=False),
        sa.Column("t_pmm", sa.Integer(), nullable=False),
        sa.Column("t_mmm", sa.Integer(), nullable=False),
        sa.Column("balance_rate", sa.Float(), nullable=True),
        sa.Column("low", sa.Float(), nullable=True),
        sa.Column("high", sa.Float(), nullable=True),
        sa.Column("null_p", sa.Float(), nullable=True),
        sa.Column("directed_status_share", sa.Float(), nullable=True),
        sa.Column("manski_low", sa.Float(), nullable=True),
        sa.Column("manski_high", sa.Float(), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("run_id", name="uq_std_run"),
    )
    op.create_index(
        "ix_std_corpus_snap", "signed_triad_diagnostics", ["corpus_id", "snapshot_id", "run_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_std_corpus_snap", table_name="signed_triad_diagnostics")
    op.drop_table("signed_triad_diagnostics")
    op.drop_index("ix_mrs_corpus_snap", table_name="multiplex_role_signatures")
    op.drop_table("multiplex_role_signatures")
    op.drop_index("ix_mpe_layer", table_name="multiplex_pair_edges")
    op.drop_index("ix_mpe_corpus_snap", table_name="multiplex_pair_edges")
    op.drop_table("multiplex_pair_edges")
