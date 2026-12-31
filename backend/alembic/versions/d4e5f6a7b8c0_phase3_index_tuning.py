"""phase3 index tuning: sqlite explicit IS 1, comparison keyset DESC, and L2 prune index

Revision ID: d4e5f6a7b8c0
Revises: c3d4e5f6a7b9
Create Date: 2026-12-23 14:40:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d4e5f6a7b8c0"
down_revision: str | None = "c3d4e5f6a7b9"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    # SQLAlchemy compiles `ResponseRelation.explicit.is_(True)` as `explicit IS 1` on SQLite,
    # so recreating the partial index with `explicit IS 1` lets SQLite actually use it.
    if dialect == "sqlite":
        op.drop_index(
            "ix_response_relations_explicit_endpoints",
            table_name="response_relations",
        )
        op.create_index(
            "ix_response_relations_explicit_endpoints",
            "response_relations",
            ["source_message_id", "target_message_id"],
            unique=False,
            sqlite_where=sa.text("explicit IS 1"),
        )

    op.create_index(
        "ix_annotations_comparison_keyset",
        "annotations",
        ["snapshot_id", sa.text("raw_confidence DESC"), "id"],
        unique=False,
        postgresql_where=sa.text(
            "superseded_by IS NULL AND kind IN ('dialogue_act', 'epistemic_state')"
        ),
        sqlite_where=sa.text(
            "superseded_by IS NULL AND kind IN ('dialogue_act', 'epistemic_state')"
        ),
    )

    op.create_index(
        "ix_snapshot_read_cache_corpus_prune",
        "snapshot_read_cache",
        ["corpus_id", sa.text("created_at DESC"), sa.text("cache_key DESC")],
        unique=False,
    )


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    op.drop_index("ix_snapshot_read_cache_corpus_prune", table_name="snapshot_read_cache")
    op.drop_index("ix_annotations_comparison_keyset", table_name="annotations")

    if dialect == "sqlite":
        op.drop_index(
            "ix_response_relations_explicit_endpoints",
            table_name="response_relations",
        )
        op.create_index(
            "ix_response_relations_explicit_endpoints",
            "response_relations",
            ["source_message_id", "target_message_id"],
            unique=False,
            sqlite_where=sa.text("explicit = 1"),
        )
