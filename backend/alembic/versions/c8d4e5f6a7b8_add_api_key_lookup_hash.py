"""Add ApiKey lookup hash index for O(1) verification

Revision ID: c8d4e5f6a7b8
Revises: b7c9d1e2f3a4
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c8d4e5f6a7b8"
down_revision: str | None = "b7c9d1e2f3a4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "api_keys",
        sa.Column("key_lookup_hash", sa.String(length=64), nullable=True),
        if_not_exists=True,
    )
    op.create_index(
        "ix_api_keys_lookup_hash",
        "api_keys",
        ["key_lookup_hash"],
        unique=False,
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index("ix_api_keys_lookup_hash", table_name="api_keys", if_exists=True)
    op.drop_column("api_keys", "key_lookup_hash", if_exists=True)
