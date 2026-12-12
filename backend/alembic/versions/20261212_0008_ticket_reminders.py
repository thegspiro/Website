"""Ticket reminders: remember when a department was last reminded about a
ticket that waits on them.

Adds one nullable column; existing rows keep NULL, which means "not
reminded". Downgrade drops the column.

Revision ID: 20261212_0008
Revises: 20261212_0007
Create Date: 2026-12-12
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261212_0008"
down_revision = "20261212_0007"
branch_labels = None
depends_on = None


def _has_column() -> bool:
    columns = sa.inspect(op.get_bind()).get_columns("tickets")
    return any(column["name"] == "reminded_at" for column in columns)


def upgrade() -> None:
    if not _has_column():
        op.add_column("tickets", sa.Column("reminded_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    if _has_column():
        op.drop_column("tickets", "reminded_at")
