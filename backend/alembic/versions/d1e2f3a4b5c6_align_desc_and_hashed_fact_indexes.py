"""Align hot-path DESC indexes and hash-bound user_facts lookup index

Revision ID: d1e2f3a4b5c6
Revises: c8d4e5f6a7b8
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d1e2f3a4b5c6"
down_revision: str | None = "c8d4e5f6a7b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index("ix_memories_user_active_rank", table_name="memories", if_exists=True)
    op.create_index(
        "ix_memories_user_active_rank",
        "memories",
        ["user_id", "is_active", sa.desc("importance"), sa.desc("created_at")],
        unique=False,
        if_not_exists=True,
    )

    op.drop_index(
        "ix_user_facts_user_confidence_seen", table_name="user_facts", if_exists=True
    )
    op.create_index(
        "ix_user_facts_user_confidence_seen",
        "user_facts",
        ["user_id", sa.desc("confidence_score"), sa.desc("last_seen")],
        unique=False,
        if_not_exists=True,
    )

    op.drop_index("ix_user_activity_user_time", table_name="user_activity", if_exists=True)
    op.create_index(
        "ix_user_activity_user_time",
        "user_activity",
        ["user_id", sa.desc("timestamp")],
        unique=False,
        if_not_exists=True,
    )

    op.drop_index("ix_user_facts_lookup", table_name="user_facts", if_exists=True)
    op.create_index(
        "ix_user_facts_lookup",
        "user_facts",
        ["user_id", "category", sa.func.md5(sa.text("fact"))],
        unique=True,
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index("ix_user_facts_lookup", table_name="user_facts", if_exists=True)
    op.create_index(
        "ix_user_facts_lookup",
        "user_facts",
        ["user_id", "category", "fact"],
        unique=True,
        if_not_exists=True,
    )

    op.drop_index("ix_user_activity_user_time", table_name="user_activity", if_exists=True)
    op.create_index(
        "ix_user_activity_user_time",
        "user_activity",
        ["user_id", "timestamp"],
        unique=False,
        if_not_exists=True,
    )

    op.drop_index(
        "ix_user_facts_user_confidence_seen", table_name="user_facts", if_exists=True
    )
    op.create_index(
        "ix_user_facts_user_confidence_seen",
        "user_facts",
        ["user_id", "confidence_score", "last_seen"],
        unique=False,
        if_not_exists=True,
    )

    op.drop_index("ix_memories_user_active_rank", table_name="memories", if_exists=True)
    op.create_index(
        "ix_memories_user_active_rank",
        "memories",
        ["user_id", "is_active", "importance", "created_at"],
        unique=False,
        if_not_exists=True,
    )
