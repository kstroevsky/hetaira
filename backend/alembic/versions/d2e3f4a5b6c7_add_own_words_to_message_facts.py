"""add the forward mark and own length to message facts

The facts are derived from the messages. They are emptied here and filled again on the next read,
and stored answers built from the old facts are dropped with them.

Revision ID: d2e3f4a5b6c7
Revises: c9d0e1f2a3b4
Create Date: 2026-12-31 09:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d2e3f4a5b6c7"
down_revision: str | None = "c9d0e1f2a3b4"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def _forget_derived_rows() -> None:
    op.execute(sa.text("DELETE FROM snapshot_message_facts"))
    op.execute(sa.text("DELETE FROM snapshot_read_cache"))


def upgrade() -> None:
    _forget_derived_rows()
    with op.batch_alter_table("snapshot_message_facts") as batch:
        batch.add_column(sa.Column("is_forwarded", sa.Boolean(), nullable=False))
        batch.add_column(sa.Column("own_char_count", sa.Integer(), nullable=False))


def downgrade() -> None:
    _forget_derived_rows()
    with op.batch_alter_table("snapshot_message_facts") as batch:
        batch.drop_column("own_char_count")
        batch.drop_column("is_forwarded")
