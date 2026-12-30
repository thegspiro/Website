"""A price list, and how often a line of a quote is paid.

Adds the table price_items, which starts empty, and the column
quote_items.billing, "once" for every existing line. Downgrade drops both.

Revision ID: 20261230_0015
Revises: 20261230_0014
Create Date: 2026-12-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261230_0015"
down_revision = "20261230_0014"
branch_labels = None
depends_on = None


def _has_billing() -> bool:
    return "billing" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("quote_items")}


def upgrade() -> None:
    if not _has_billing():
        op.add_column(
            "quote_items",
            sa.Column("billing", sa.String(8), nullable=False, server_default="once"),
        )
    if sa.inspect(op.get_bind()).has_table("price_items"):
        return
    op.create_table(
        "price_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("description", sa.String(255), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("billing", sa.String(8), nullable=False),
        sa.Column("unit_cents", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
    )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("price_items"):
        op.drop_table("price_items")
    if _has_billing():
        op.drop_column("quote_items", "billing")
