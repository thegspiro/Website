"""Ticket reminders: remember when a department was last reminded about a
ticket that waits on them, and which email carried the reminder.

Adds two nullable columns and one foreign key; existing rows keep NULL,
which means "not reminded". Downgrade drops them.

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

FK_NAME = "fk_tickets_reminder_email"


def _columns() -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns("tickets")}


def _has_fk() -> bool:
    keys = sa.inspect(op.get_bind()).get_foreign_keys("tickets")
    return any(key.get("name") == FK_NAME for key in keys)


def upgrade() -> None:
    columns = _columns()
    if "reminded_at" not in columns:
        op.add_column("tickets", sa.Column("reminded_at", sa.DateTime(), nullable=True))
    if "reminder_email_id" not in columns:
        op.add_column("tickets", sa.Column("reminder_email_id", sa.Integer(), nullable=True))
    if not _has_fk():
        op.create_foreign_key(
            FK_NAME, "tickets", "email_outbox", ["reminder_email_id"], ["id"], ondelete="SET NULL"
        )


def downgrade() -> None:
    if _has_fk():
        op.drop_constraint(FK_NAME, "tickets", type_="foreignkey")
    columns = _columns()
    if "reminder_email_id" in columns:
        op.drop_column("tickets", "reminder_email_id")
    if "reminded_at" in columns:
        op.drop_column("tickets", "reminded_at")
