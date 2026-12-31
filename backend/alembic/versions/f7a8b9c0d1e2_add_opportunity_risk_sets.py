"""add opportunity risk sets

Revision ID: f7a8b9c0d1e2
Revises: e6f7a8b9c0d1
Create Date: 2026-09-27 02:20:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f7a8b9c0d1e2"
down_revision: str | None = "e6f7a8b9c0d1"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "opportunity_sets",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("estimand", sa.String(length=80), nullable=False),
        sa.Column("policy", sa.String(length=120), nullable=False),
        sa.Column("policy_version", sa.String(length=80), nullable=False),
        sa.Column("configuration", sa.JSON(), nullable=False),
        sa.Column("observation_profile_ids", sa.JSON(), nullable=False),
        sa.Column("observation_profile_hashes", sa.JSON(), nullable=False),
        sa.Column("risk_set_count", sa.Integer(), nullable=False),
        sa.Column("resolved_sender_event_count", sa.Integer(), nullable=False),
        sa.Column("response_opportunity_count", sa.Integer(), nullable=False),
        sa.Column("choice_informative_count", sa.Integer(), nullable=False),
        sa.Column("observed_receiver_mismatch_count", sa.Integer(), nullable=False),
        sa.Column("excluded_observed_event_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in (
        "snapshot_id",
        "estimand",
        "policy",
        "policy_version",
        "status",
        "content_hash",
    ):
        op.create_index(
            op.f(f"ix_opportunity_sets_{column}"),
            "opportunity_sets",
            [column],
            unique=column == "content_hash",
        )

    op.create_table(
        "risk_sets",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("opportunity_set_id", sa.String(length=36), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("event_message_id", sa.String(length=36), nullable=False),
        sa.Column("conversation_id", sa.String(length=36), nullable=False),
        sa.Column("event_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sender_id", sa.String(length=36), nullable=True),
        sa.Column("observed_relation_id", sa.String(length=36), nullable=True),
        sa.Column("observed_target_message_id", sa.String(length=36), nullable=True),
        sa.Column("observed_receiver_id", sa.String(length=36), nullable=True),
        sa.Column("eligible_receiver_ids", sa.JSON(), nullable=False),
        sa.Column("eligible_receiver_count", sa.Integer(), nullable=False),
        sa.Column("eligibility_basis", sa.String(length=120), nullable=False),
        sa.Column("event_status", sa.String(length=64), nullable=False),
        sa.Column("exclusion_reason", sa.String(length=120), nullable=True),
        sa.Column("observed_receiver_mismatch", sa.Boolean(), nullable=False),
        sa.Column("response_opportunity", sa.Boolean(), nullable=False),
        sa.Column("choice_informative", sa.Boolean(), nullable=False),
        sa.Column("stable_order_key", sa.JSON(), nullable=False),
        sa.Column("uncertainty", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["event_message_id"], ["messages.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["observed_relation_id"], ["response_relations.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["observed_target_message_id"], ["messages.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["opportunity_set_id"], ["opportunity_sets.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["observed_receiver_id"], ["participants.id"]),
        sa.ForeignKeyConstraint(["sender_id"], ["participants.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "opportunity_set_id",
            "event_message_id",
            name="uq_risk_set_opportunity_event",
        ),
        sa.UniqueConstraint(
            "opportunity_set_id",
            "ordinal",
            name="uq_risk_set_opportunity_ordinal",
        ),
    )
    for column in (
        "opportunity_set_id",
        "event_message_id",
        "conversation_id",
        "event_at",
        "sender_id",
        "observed_relation_id",
        "observed_target_message_id",
        "observed_receiver_id",
        "eligibility_basis",
        "event_status",
        "exclusion_reason",
    ):
        op.create_index(op.f(f"ix_risk_sets_{column}"), "risk_sets", [column])


def downgrade() -> None:
    op.drop_table("risk_sets")
    op.drop_table("opportunity_sets")
