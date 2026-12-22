"""add feature availability provenance

Revision ID: a8b9c0d1e2f3
Revises: f7a8b9c0d1e2
Create Date: 2026-09-27 03:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a8b9c0d1e2f3"
down_revision: str | None = "f7a8b9c0d1e2"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


FEATURE_COLUMNS = (
    ("event_at", sa.DateTime(timezone=True)),
    ("input_available_at", sa.DateTime(timezone=True)),
    ("input_availability_status", sa.String(length=32)),
    ("fit_available_at", sa.DateTime(timezone=True)),
    ("fit_availability_status", sa.String(length=32)),
    ("available_at", sa.DateTime(timezone=True)),
    ("availability_status", sa.String(length=32)),
    ("support_start_at", sa.DateTime(timezone=True)),
    ("support_end_at", sa.DateTime(timezone=True)),
    ("computed_at", sa.DateTime(timezone=True)),
    ("availability_provenance", sa.JSON()),
)

MANIFEST_COLUMNS = (
    ("max_input_available_at", sa.DateTime(timezone=True)),
    ("input_availability_status", sa.String(length=32)),
    ("max_fit_available_at", sa.DateTime(timezone=True)),
    ("fit_availability_status", sa.String(length=32)),
    ("available_at", sa.DateTime(timezone=True)),
    ("availability_status", sa.String(length=32)),
    ("support_start_at", sa.DateTime(timezone=True)),
    ("support_end_at", sa.DateTime(timezone=True)),
    ("computed_at", sa.DateTime(timezone=True)),
    ("availability_provenance", sa.JSON()),
)


def upgrade() -> None:
    for name, type_ in FEATURE_COLUMNS:
        op.add_column("message_features", sa.Column(name, type_, nullable=True))
    for name in (
        "event_at",
        "input_available_at",
        "input_availability_status",
        "fit_available_at",
        "fit_availability_status",
        "available_at",
        "availability_status",
        "computed_at",
    ):
        op.create_index(op.f(f"ix_message_features_{name}"), "message_features", [name])

    for name, type_ in MANIFEST_COLUMNS:
        op.add_column("feature_set_manifests", sa.Column(name, type_, nullable=True))
    for name in (
        "input_availability_status",
        "fit_availability_status",
        "available_at",
        "availability_status",
        "computed_at",
    ):
        op.create_index(
            op.f(f"ix_feature_set_manifests_{name}"),
            "feature_set_manifests",
            [name],
        )

    op.execute(
        "UPDATE message_features SET input_availability_status = 'UNKNOWN', "
        "fit_availability_status = 'UNKNOWN', availability_status = 'UNKNOWN', "
        "computed_at = created_at, availability_provenance = '{}' "
        "WHERE input_availability_status IS NULL"
    )
    op.execute(
        "UPDATE feature_set_manifests SET input_availability_status = 'UNKNOWN', "
        "fit_availability_status = 'UNKNOWN', availability_status = 'UNKNOWN', "
        "computed_at = created_at, availability_provenance = '{}' "
        "WHERE input_availability_status IS NULL"
    )


def downgrade() -> None:
    for name in (
        "input_availability_status",
        "fit_availability_status",
        "available_at",
        "availability_status",
        "computed_at",
    ):
        op.drop_index(op.f(f"ix_feature_set_manifests_{name}"), table_name="feature_set_manifests")
    for name, _type in reversed(MANIFEST_COLUMNS):
        op.drop_column("feature_set_manifests", name)

    for name in (
        "event_at",
        "input_available_at",
        "input_availability_status",
        "fit_available_at",
        "fit_availability_status",
        "available_at",
        "availability_status",
        "computed_at",
    ):
        op.drop_index(op.f(f"ix_message_features_{name}"), table_name="message_features")
    for name, _type in reversed(FEATURE_COLUMNS):
        op.drop_column("message_features", name)
