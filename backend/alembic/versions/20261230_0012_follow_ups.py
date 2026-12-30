"""Follow-up dates on quote requests, messages, quotes and departments.

Adds one table and changes nothing that exists. Downgrade drops it, and the
follow-ups saved in it are lost.

Revision ID: 20261230_0012
Revises: 20261225_0011
Create Date: 2026-12-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261230_0012"
down_revision = "20261225_0011"
branch_labels = None
depends_on = None

# Column, and the table it points at. Each row sets exactly one.
TARGETS = (
    ("quote_request_id", "quote_requests"),
    ("contact_message_id", "contact_messages"),
    ("quote_id", "quotes"),
    ("department_id", "departments"),
)


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("follow_ups"):
        return
    op.create_table(
        "follow_ups",
        sa.Column("id", sa.Integer(), primary_key=True),
        *(
            sa.Column(
                column,
                sa.Integer(),
                sa.ForeignKey(f"{table}.id", ondelete="CASCADE"),
                nullable=True,
                index=True,
            )
            for column, table in TARGETS
        ),
        sa.Column("due_on", sa.Date(), nullable=False),
        sa.Column("note", sa.String(200), nullable=False, server_default=""),
        sa.Column(
            "created_by",
            sa.Integer(),
            sa.ForeignKey("admin_users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("done_at", sa.DateTime(), nullable=True),
        sa.Index("ix_follow_ups_open", "done_at", "due_on"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
    )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("follow_ups"):
        op.drop_table("follow_ups")
