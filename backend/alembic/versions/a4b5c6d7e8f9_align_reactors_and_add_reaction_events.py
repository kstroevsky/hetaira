"""align live reactors and add snapshot_reaction_events

Revision ID: a4b5c6d7e8f9
Revises: e3f4a5b6c7d8
Create Date: 2026-12-31 15:40:00
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa

from alembic import op

revision: str = "a4b5c6d7e8f9"
down_revision: str | None = "e3f4a5b6c7d8"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

_NEW_REACTOR_COLUMNS = ("corpus_id", "revision_id", "names_listed", "names_total")
_CORPUS_FK = "fk_snapshot_message_reactors_corpus_id"
_REVISION_FK = "fk_snapshot_message_reactors_revision_id"
_CORPUS_SNAP_IX = "ix_snapshot_message_reactors_corpus_snap"


def _as_reactions(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if isinstance(value, str):
        loaded = json.loads(value)
        return loaded if isinstance(loaded, list) else []
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    return []


def _backfill_reactors(connection: sa.Connection) -> None:
    snapshots = {
        row.id: row.corpus_id
        for row in connection.execute(sa.text("SELECT id, corpus_id FROM corpus_snapshots"))
    }
    revisions = {
        (row.snapshot_id, row.message_id): row.revision_id
        for row in connection.execute(
            sa.text(
                "SELECT snapshot_id, message_id, revision_id FROM snapshot_message_revisions"
            )
        )
    }
    listed: Counter[tuple[str, str, str]] = Counter()
    reactor_rows = list(
        connection.execute(
            sa.text(
                "SELECT snapshot_id, message_id, reaction_key, reactor_external_id "
                "FROM snapshot_message_reactors"
            )
        )
    )
    for row in reactor_rows:
        listed[(row.snapshot_id, row.message_id, row.reaction_key)] += 1
    totals: dict[tuple[str, str, str], int] = {}
    for row in connection.execute(
        sa.text(
            "SELECT snapshot_id, message_id, reactions FROM snapshot_message_observations"
        )
    ):
        for item in _as_reactions(row.reactions):
            key = item.get("emoji")
            if not key:
                continue
            totals[(row.snapshot_id, row.message_id, str(key))] = int(item.get("count") or 0)
    for row in reactor_rows:
        corpus_id = snapshots.get(row.snapshot_id)
        revision_id = revisions.get((row.snapshot_id, row.message_id))
        if corpus_id is None or revision_id is None:
            raise RuntimeError(
                "snapshot_message_reactors row is missing corpus or snapshot revision pin"
            )
        names_listed = listed[(row.snapshot_id, row.message_id, row.reaction_key)]
        names_total = totals.get(
            (row.snapshot_id, row.message_id, row.reaction_key), names_listed
        )
        connection.execute(
            sa.text(
                "UPDATE snapshot_message_reactors SET corpus_id = :corpus_id, "
                "revision_id = :revision_id, names_listed = :names_listed, "
                "names_total = :names_total "
                "WHERE snapshot_id = :snapshot_id AND message_id = :message_id "
                "AND reaction_key = :reaction_key "
                "AND reactor_external_id = :reactor_external_id"
            ),
            {
                "corpus_id": corpus_id,
                "revision_id": revision_id,
                "names_listed": names_listed,
                "names_total": names_total,
                "snapshot_id": row.snapshot_id,
                "message_id": row.message_id,
                "reaction_key": row.reaction_key,
                "reactor_external_id": row.reactor_external_id,
            },
        )


def _backfill_events(connection: sa.Connection) -> None:
    snapshots = {
        row.id: row.corpus_id
        for row in connection.execute(sa.text("SELECT id, corpus_id FROM corpus_snapshots"))
    }
    revisions = {
        (row.snapshot_id, row.message_id): row.revision_id
        for row in connection.execute(
            sa.text(
                "SELECT snapshot_id, message_id, revision_id FROM snapshot_message_revisions"
            )
        )
    }
    listed: Counter[tuple[str, str, str]] = Counter()
    for row in connection.execute(
        sa.text(
            "SELECT snapshot_id, message_id, reaction_key FROM snapshot_message_reactors"
        )
    ):
        listed[(row.snapshot_id, row.message_id, row.reaction_key)] += 1
    totals: dict[tuple[str, str, str], int] = {}
    for row in connection.execute(
        sa.text(
            "SELECT snapshot_id, message_id, reactions FROM snapshot_message_observations"
        )
    ):
        for item in _as_reactions(row.reactions):
            key = item.get("emoji")
            if not key:
                continue
            totals[(row.snapshot_id, row.message_id, str(key))] = int(item.get("count") or 0)
    keys = set(listed) | set(totals)
    for snapshot_id, message_id, reaction_key in sorted(keys):
        corpus_id = snapshots.get(snapshot_id)
        revision_id = revisions.get((snapshot_id, message_id))
        if corpus_id is None or revision_id is None:
            continue
        names_listed = listed[(snapshot_id, message_id, reaction_key)]
        names_total = totals.get((snapshot_id, message_id, reaction_key), names_listed)
        connection.execute(
            sa.text(
                "INSERT INTO snapshot_reaction_events ("
                "snapshot_id, message_id, reaction_key, corpus_id, revision_id, "
                "names_listed, names_total, grounding_bits, time_slice"
                ") VALUES ("
                ":snapshot_id, :message_id, :reaction_key, :corpus_id, :revision_id, "
                ":names_listed, :names_total, 0, 'all')"
            ),
            {
                "snapshot_id": snapshot_id,
                "message_id": message_id,
                "reaction_key": reaction_key,
                "corpus_id": corpus_id,
                "revision_id": revision_id,
                "names_listed": names_listed,
                "names_total": names_total,
            },
        )


def upgrade() -> None:
    bind = op.get_bind()
    sqlite = bind.dialect.name == "sqlite"
    new_columns = (
        sa.Column("corpus_id", sa.String(36), nullable=True),
        sa.Column("revision_id", sa.String(36), nullable=True),
        sa.Column("names_listed", sa.Integer(), nullable=True),
        sa.Column("names_total", sa.Integer(), nullable=True),
    )
    if sqlite:
        with op.batch_alter_table("snapshot_message_reactors") as batch:
            for column in new_columns:
                batch.add_column(column)
    else:
        for column in new_columns:
            op.add_column("snapshot_message_reactors", column)

    _backfill_reactors(bind)

    if sqlite:
        with op.batch_alter_table("snapshot_message_reactors") as batch:
            for name in _NEW_REACTOR_COLUMNS:
                batch.alter_column(name, nullable=False)
            batch.create_foreign_key(
                _CORPUS_FK, "corpora", ["corpus_id"], ["id"], ondelete="CASCADE"
            )
            batch.create_foreign_key(
                _REVISION_FK,
                "message_revisions",
                ["revision_id"],
                ["id"],
                ondelete="CASCADE",
            )
            batch.create_index(_CORPUS_SNAP_IX, ["corpus_id", "snapshot_id"])
    else:
        for name in _NEW_REACTOR_COLUMNS:
            op.alter_column("snapshot_message_reactors", name, nullable=False)
        op.create_foreign_key(
            _CORPUS_FK,
            "snapshot_message_reactors",
            "corpora",
            ["corpus_id"],
            ["id"],
            ondelete="CASCADE",
        )
        op.create_foreign_key(
            _REVISION_FK,
            "snapshot_message_reactors",
            "message_revisions",
            ["revision_id"],
            ["id"],
            ondelete="CASCADE",
        )
        op.create_index(
            _CORPUS_SNAP_IX, "snapshot_message_reactors", ["corpus_id", "snapshot_id"]
        )

    op.create_table(
        "snapshot_reaction_events",
        sa.Column("snapshot_id", sa.String(36), nullable=False),
        sa.Column("message_id", sa.String(36), nullable=False),
        sa.Column("reaction_key", sa.String(240), nullable=False),
        sa.Column("corpus_id", sa.String(36), nullable=False),
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("names_listed", sa.Integer(), nullable=False),
        sa.Column("names_total", sa.Integer(), nullable=False),
        sa.Column("grounding_bits", sa.BigInteger(), nullable=False),
        sa.Column("time_slice", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["corpus_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["corpus_id"], ["corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revision_id"], ["message_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("snapshot_id", "message_id", "reaction_key"),
    )
    op.create_index(
        "ix_snapshot_reaction_events_corpus_snap",
        "snapshot_reaction_events",
        ["corpus_id", "snapshot_id"],
    )
    _backfill_events(bind)


def downgrade() -> None:
    op.drop_index(
        "ix_snapshot_reaction_events_corpus_snap", table_name="snapshot_reaction_events"
    )
    op.drop_table("snapshot_reaction_events")
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("snapshot_message_reactors") as batch:
            batch.drop_index(_CORPUS_SNAP_IX)
            batch.drop_constraint(_CORPUS_FK, type_="foreignkey")
            batch.drop_constraint(_REVISION_FK, type_="foreignkey")
            for name in reversed(_NEW_REACTOR_COLUMNS):
                batch.drop_column(name)
    else:
        op.drop_index(_CORPUS_SNAP_IX, table_name="snapshot_message_reactors")
        op.drop_constraint(_REVISION_FK, "snapshot_message_reactors", type_="foreignkey")
        op.drop_constraint(_CORPUS_FK, "snapshot_message_reactors", type_="foreignkey")
        for name in reversed(_NEW_REACTOR_COLUMNS):
            op.drop_column("snapshot_message_reactors", name)
