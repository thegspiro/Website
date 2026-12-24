"""Replies to quote requests and contact messages, and turning them into
tickets.

Adds one table, inquiry_replies, and one nullable column with a foreign key
on each of quote_requests, contact_messages and ticket_messages. Existing
rows keep NULL. Downgrade drops them, with the saved replies; tickets made
from an inquiry stay.

Revision ID: 20261224_0009
Revises: 20261212_0008
Create Date: 2026-12-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261224_0009"
down_revision = "20261212_0008"
branch_labels = None
depends_on = None

# Table, new column, foreign key name, table it points at.
LINKS = (
    ("quote_requests", "ticket_id", "fk_quote_requests_ticket", "tickets"),
    ("contact_messages", "ticket_id", "fk_contact_messages_ticket", "tickets"),
    ("ticket_messages", "email_id", "fk_ticket_messages_email", "email_outbox"),
)


def _has_column(table: str, column: str) -> bool:
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _has_fk(table: str, name: str) -> bool:
    return any(k.get("name") == name for k in sa.inspect(op.get_bind()).get_foreign_keys(table))


def _link(column: str, target: str, ondelete: str) -> sa.Column:
    return sa.Column(column, sa.Integer(), sa.ForeignKey(target, ondelete=ondelete), nullable=True)


def upgrade() -> None:
    for table, column, name, target in LINKS:
        if not _has_column(table, column):
            op.add_column(table, sa.Column(column, sa.Integer(), nullable=True))
        if not _has_fk(table, name):
            op.create_foreign_key(name, table, target, [column], ["id"], ondelete="SET NULL")
    if sa.inspect(op.get_bind()).has_table("inquiry_replies"):
        return
    op.create_table(
        "inquiry_replies",
        sa.Column("id", sa.Integer(), primary_key=True),
        _link("quote_request_id", "quote_requests.id", "CASCADE"),
        _link("contact_message_id", "contact_messages.id", "CASCADE"),
        sa.Column("author_type", sa.String(16), nullable=False),
        _link("admin_user_id", "admin_users.id", "SET NULL"),
        sa.Column("body", sa.Text(), nullable=False),
        _link("email_id", "email_outbox.id", "SET NULL"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
    )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("inquiry_replies"):
        op.drop_table("inquiry_replies")
    for table, column, name, _ in LINKS:
        if _has_fk(table, name):
            op.drop_constraint(name, table, type_="foreignkey")
        if _has_column(table, column):
            op.drop_column(table, column)
