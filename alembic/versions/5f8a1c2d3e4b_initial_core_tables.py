"""Create core tables

Revision ID: 5f8a1c2d3e4b
Revises:
Create Date: 2026-12-01

Alembic owns the schema from this revision onward. The core ORM tables are
created before ``user_facts`` and the hot-path indexes migration. The
operations are idempotent so databases previously bootstrapped by
``Base.metadata.create_all`` can be stamped once and upgraded safely.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, UUID

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5f8a1c2d3e4b"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


DEFAULT_USER_ID = "11111111-1111-1111-1111-111111111111"
NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("username", sa.String(length=100), nullable=False, unique=True),
        sa.Column("display_name", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        if_not_exists=True,
    )

    op.create_table(
        "api_keys",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("key_hash", sa.String(length=255), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("role", sa.String(length=50), server_default="user", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        if_not_exists=True,
    )
    op.create_index(
        "ix_api_keys_key_hash", "api_keys", ["key_hash"], if_not_exists=True
    )
    op.create_index(
        "ix_api_keys_user_id", "api_keys", ["user_id"], if_not_exists=True
    )

    op.create_table(
        "memories",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("tags", ARRAY(sa.String(length=50)), nullable=True),
        sa.Column(
            "memory_type",
            sa.String(length=50),
            server_default="general",
            nullable=False,
        ),
        sa.Column("importance", sa.Float(), server_default="0.5", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("vector_id", sa.String(length=100), nullable=True),
        if_not_exists=True,
    )
    op.create_index(
        "ix_memories_user_id", "memories", ["user_id"], if_not_exists=True
    )
    op.create_index(
        "ix_memories_type", "memories", ["memory_type"], if_not_exists=True
    )

    op.create_table(
        "user_activity",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("app_name", sa.String(length=100), nullable=True),
        sa.Column("file_path", sa.Text(), nullable=True),
        sa.Column("action", sa.String(length=50), nullable=False),
        sa.Column("metadata_json", sa.Text(), nullable=True),
        sa.Column("timestamp", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        if_not_exists=True,
    )
    op.create_index(
        "ix_user_activity_user_id", "user_activity", ["user_id"], if_not_exists=True
    )
    op.create_index(
        "ix_user_activity_timestamp", "user_activity", ["timestamp"], if_not_exists=True
    )

    # Keep anonymous API/web requests working in production, where startup
    # schema bootstrapping is disabled and Alembic is the schema authority.
    op.execute(
        sa.text(
            "INSERT INTO users (id, username, display_name, is_active) "
            f"VALUES (CAST('{DEFAULT_USER_ID}' AS UUID), 'default', 'Local User', TRUE) "
            "ON CONFLICT (id) DO NOTHING"
        )
    )


def downgrade() -> None:
    op.drop_index(
        "ix_user_activity_timestamp", table_name="user_activity", if_exists=True
    )
    op.drop_index("ix_user_activity_user_id", table_name="user_activity", if_exists=True)
    op.drop_table("user_activity", if_exists=True)

    op.drop_index("ix_memories_type", table_name="memories", if_exists=True)
    op.drop_index("ix_memories_user_id", table_name="memories", if_exists=True)
    op.drop_table("memories", if_exists=True)

    op.drop_index("ix_api_keys_user_id", table_name="api_keys", if_exists=True)
    op.drop_index("ix_api_keys_key_hash", table_name="api_keys", if_exists=True)
    op.drop_table("api_keys", if_exists=True)

    op.drop_table("users", if_exists=True)
