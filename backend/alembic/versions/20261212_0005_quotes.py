"""Quotes: priced quotes for departments, accepted or declined in the portal.

Adds two tables; nothing existing changes. Downgrade drops them and every
quote in them; back up with mysqldump first.

Revision ID: 20261212_0005
Revises: 20261212_0004
Create Date: 2026-12-12
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261212_0005"
down_revision = "20261212_0004"
branch_labels = None
depends_on = None

TABLE_ARGS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_unicode_ci",
}


def _missing(name: str) -> bool:
    return not sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _missing("quotes"):
        op.create_table(
            "quotes",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "department_id",
                sa.Integer(),
                sa.ForeignKey("departments.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("title", sa.String(200), nullable=False),
            sa.Column("status", sa.String(16), nullable=False),
            sa.Column("valid_until", sa.Date(), nullable=True),
            sa.Column("note", sa.Text(), nullable=False),
            sa.Column("total_cents", sa.Integer(), nullable=False),
            sa.Column(
                "created_by",
                sa.Integer(),
                sa.ForeignKey("admin_users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "decided_by",
                sa.Integer(),
                sa.ForeignKey("customer_users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.Column("sent_at", sa.DateTime(), nullable=True),
            sa.Column("decided_at", sa.DateTime(), nullable=True),
            sa.Index("ix_quotes_department", "department_id", "id"),
            **TABLE_ARGS,
        )
    if _missing("quote_items"):
        op.create_table(
            "quote_items",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "quote_id",
                sa.Integer(),
                sa.ForeignKey("quotes.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("position", sa.Integer(), nullable=False),
            sa.Column("kind", sa.String(16), nullable=False),
            sa.Column("description", sa.String(255), nullable=False),
            sa.Column("quantity", sa.Numeric(10, 2), nullable=False),
            sa.Column("unit_cents", sa.Integer(), nullable=False),
            sa.Column("line_cents", sa.Integer(), nullable=False),
            sa.Index("ix_quote_items_quote", "quote_id", "position"),
            **TABLE_ARGS,
        )


def downgrade() -> None:
    for name in ("quote_items", "quotes"):
        if not _missing(name):
            op.drop_table(name)
