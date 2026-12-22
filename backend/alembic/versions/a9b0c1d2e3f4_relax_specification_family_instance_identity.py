"""relax specification family instance identity

Revision ID: a9b0c1d2e3f4
Revises: f8a9b0c1d2e3
Create Date: 2026-09-27 07:45:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "a9b0c1d2e3f4"
down_revision: str | None = "f8a9b0c1d2e3"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("specification_families") as batch_op:
        batch_op.drop_constraint("uq_specification_family_manifest", type_="unique")


def downgrade() -> None:
    with op.batch_alter_table("specification_families") as batch_op:
        batch_op.create_unique_constraint(
            "uq_specification_family_manifest",
            ["population_manifest_id", "family_key", "family_version", "manifest_role"],
        )
