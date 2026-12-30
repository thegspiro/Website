"""Why a sale was lost: a reason and a comment on quotes and quote requests.

Adds two columns to each table, empty for every existing row. Downgrade drops
them, and the reasons saved in them are lost.

Revision ID: 20261230_0014
Revises: 20261230_0013
Create Date: 2026-12-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261230_0014"
down_revision = "20261230_0013"
branch_labels = None
depends_on = None

TABLES = ("quotes", "quote_requests")
COLUMNS = (("lost_reason", 24), ("lost_note", 500))


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    for table in TABLES:
        existing = _columns(table)
        for name, length in COLUMNS:
            if name not in existing:
                op.add_column(
                    table, sa.Column(name, sa.String(length), nullable=False, server_default="")
                )


def downgrade() -> None:
    for table in TABLES:
        existing = _columns(table)
        for name, _ in COLUMNS:
            if name in existing:
                op.drop_column(table, name)
