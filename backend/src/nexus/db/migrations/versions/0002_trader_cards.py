"""trader cards

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-28 14:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "trader_cards",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("owner_id", sa.String(length=40), nullable=False),
        sa.Column("environment", sa.String(length=20), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column(
            "payload",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("trader_cards", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_trader_cards_owner_id"), ["owner_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("trader_cards", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_trader_cards_owner_id"))
    op.drop_table("trader_cards")
