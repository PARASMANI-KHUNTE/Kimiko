"""Add UserFact

Revision ID: 904f1b76fdd3
Revises: 5f8a1c2d3e4b
Create Date: 2026-03-08 11:34:24.778849
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "904f1b76fdd3"
down_revision: str | None = "5f8a1c2d3e4b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "user_facts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("category", sa.String(length=50), nullable=False),
        sa.Column("fact", sa.Text(), nullable=False),
        sa.Column("confidence_score", sa.Float(), nullable=False),
        sa.Column("verification_count", sa.Integer(), nullable=False),
        sa.Column("importance", sa.Float(), nullable=False),
        sa.Column(
            "last_seen",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        "ix_user_facts_category",
        "user_facts",
        ["category"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        "ix_user_facts_lookup",
        "user_facts",
        ["user_id", "category", "fact"],
        unique=True,
        if_not_exists=True,
    )
    op.create_index(
        "ix_user_facts_user_id",
        "user_facts",
        ["user_id"],
        unique=False,
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index("ix_user_facts_user_id", table_name="user_facts", if_exists=True)
    op.drop_index("ix_user_facts_lookup", table_name="user_facts", if_exists=True)
    op.drop_index("ix_user_facts_category", table_name="user_facts", if_exists=True)
    op.drop_table("user_facts", if_exists=True)
