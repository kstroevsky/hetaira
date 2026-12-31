"""add psych frontier dynamics

Revision ID: a0b1c2d3e4f5
Revises: f9a0b1c2d3e4
Create Date: 2026-12-31 16:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a0b1c2d3e4f5"
down_revision: str | None = "f9a0b1c2d3e4"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "psych_idio_day_states",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("node_id", sa.String(40), nullable=False),
        sa.Column("day", sa.Integer(), nullable=False),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("n", sa.Integer(), nullable=False),
        sa.Column("missing", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("run_id", "participant_id", "node_id", "day", name="uq_pids"),
    )
    op.create_index(
        "ix_pids_corpus_snap",
        "psych_idio_day_states",
        ["corpus_id", "snapshot_id", "participant_id"],
    )

    op.create_table(
        "psych_idio_edges",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("network_kind", sa.String(24), nullable=False),
        sa.Column("from_node", sa.String(40), nullable=False),
        sa.Column("to_node", sa.String(40), nullable=False),
        sa.Column("weight", sa.Float(), nullable=True),
        sa.Column("boot_inclusion", sa.Float(), nullable=True),
        sa.Column("boot_low", sa.Float(), nullable=True),
        sa.Column("boot_high", sa.Float(), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "run_id", "participant_id", "network_kind", "from_node", "to_node", name="uq_pie"
        ),
    )
    op.create_index(
        "ix_pie_corpus_snap", "psych_idio_edges", ["corpus_id", "snapshot_id", "participant_id"]
    )

    op.create_table(
        "psych_idio_loops",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("loop_hash", sa.String(64), nullable=False),
        sa.Column("node_cycle", sa.JSON(), nullable=False),
        sa.Column("strength", sa.Float(), nullable=False),
        sa.Column("evidence_days", sa.JSON(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("run_id", "participant_id", "loop_hash", name="uq_pil"),
    )
    op.create_index(
        "ix_pil_corpus_snap", "psych_idio_loops", ["corpus_id", "snapshot_id", "participant_id"]
    )

    op.create_table(
        "psych_narrative_episodes",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("message_id", sa.String(36), nullable=False),
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("span_start", sa.Integer(), nullable=False),
        sa.Column("span_end", sa.Integer(), nullable=False),
        sa.Column("redemption", sa.Boolean(), nullable=True),
        sa.Column("contamination", sa.Boolean(), nullable=True),
        sa.Column("agency", sa.Boolean(), nullable=True),
        sa.Column("communion", sa.Boolean(), nullable=True),
        sa.Column("exploratory", sa.Boolean(), nullable=True),
        sa.Column("defensive_closure", sa.Boolean(), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "run_id", "message_id", "revision_id", "span_start", "span_end", name="uq_pne"
        ),
    )
    op.create_index(
        "ix_pne_corpus_snap",
        "psych_narrative_episodes",
        ["corpus_id", "snapshot_id", "participant_id"],
    )

    op.create_table(
        "psych_cope_acts",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("message_id", sa.String(36), nullable=False),
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("span_start", sa.Integer(), nullable=False),
        sa.Column("span_end", sa.Integer(), nullable=False),
        sa.Column("trigger_kind", sa.String(32), nullable=False),
        sa.Column("family", sa.String(24), nullable=False),
        sa.Column("window_id", sa.String(36), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "run_id", "message_id", "span_start", "span_end", "family", name="uq_pca"
        ),
    )
    op.create_index(
        "ix_pca_corpus_snap", "psych_cope_acts", ["corpus_id", "snapshot_id", "participant_id"]
    )

    op.create_table(
        "psych_frame_acts",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("message_id", sa.String(36), nullable=False),
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("span_start", sa.Integer(), nullable=False),
        sa.Column("span_end", sa.Integer(), nullable=False),
        sa.Column("act_id", sa.String(32), nullable=False),
        sa.Column("family", sa.String(24), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "run_id", "message_id", "span_start", "span_end", "act_id", name="uq_pfa"
        ),
    )
    op.create_index(
        "ix_pfa_corpus_snap", "psych_frame_acts", ["corpus_id", "snapshot_id", "participant_id"]
    )

    op.create_table(
        "psych_johari_cells",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("construct_key", sa.String(40), nullable=False),
        sa.Column("stream_a", sa.String(16), nullable=False),
        sa.Column("stream_b", sa.String(16), nullable=False),
        sa.Column("stream_c", sa.String(16), nullable=False),
        sa.Column("quadrant", sa.String(32), nullable=False),
        sa.Column("competing", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("run_id", "participant_id", "construct_key", name="uq_pjc"),
    )
    op.create_index(
        "ix_pjc_corpus_snap", "psych_johari_cells", ["corpus_id", "snapshot_id", "participant_id"]
    )

    op.create_table(
        "psych_ipc_turns",
        sa.Column("id", sa.String(36), primary_key=True, nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("participant_id", sa.String(36), nullable=False),
        sa.Column("partner_id", sa.String(36), nullable=False),
        sa.Column("message_id", sa.String(36), nullable=False),
        sa.Column("next_message_id", sa.String(36), nullable=False),
        sa.Column("agency", sa.Float(), nullable=False),
        sa.Column("communion", sa.Float(), nullable=False),
        sa.Column("next_agency", sa.Float(), nullable=False),
        sa.Column("next_communion", sa.Float(), nullable=False),
        sa.Column("comp", sa.Float(), nullable=False),
        sa.Column("anti_agency", sa.Boolean(), nullable=False),
        sa.Column("damp", sa.Boolean(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["participant_id"], ["participants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["partner_id"], ["participants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["next_message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "run_id", "participant_id", "partner_id", "message_id", "next_message_id", name="uq_pit"
        ),
    )
    op.create_index(
        "ix_pit_corpus_snap", "psych_ipc_turns", ["corpus_id", "snapshot_id", "participant_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_pit_corpus_snap", table_name="psych_ipc_turns")
    op.drop_table("psych_ipc_turns")
    op.drop_index("ix_pjc_corpus_snap", table_name="psych_johari_cells")
    op.drop_table("psych_johari_cells")
    op.drop_index("ix_pfa_corpus_snap", table_name="psych_frame_acts")
    op.drop_table("psych_frame_acts")
    op.drop_index("ix_pca_corpus_snap", table_name="psych_cope_acts")
    op.drop_table("psych_cope_acts")
    op.drop_index("ix_pne_corpus_snap", table_name="psych_narrative_episodes")
    op.drop_table("psych_narrative_episodes")
    op.drop_index("ix_pil_corpus_snap", table_name="psych_idio_loops")
    op.drop_table("psych_idio_loops")
    op.drop_index("ix_pie_corpus_snap", table_name="psych_idio_edges")
    op.drop_table("psych_idio_edges")
    op.drop_index("ix_pids_corpus_snap", table_name="psych_idio_day_states")
    op.drop_table("psych_idio_day_states")
