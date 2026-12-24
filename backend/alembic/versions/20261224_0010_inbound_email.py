"""Reading emailed answers: remember the Message-ID of each email sent, so an
answer finds its conversation, and which emails were already added.

Adds two nullable columns and an index to email_outbox, and one table. Rows
already in the outbox keep NULL. Downgrade drops them; answers already added
to a conversation stay.

Revision ID: 20261224_0010
Revises: 20261224_0009
Create Date: 2026-12-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261224_0010"
down_revision = "20261224_0009"
branch_labels = None
depends_on = None

INDEX = "ix_email_outbox_message_id"
COLUMNS = ("message_id", "in_reply_to")


def _columns() -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns("email_outbox")}


def _has_index() -> bool:
    return any(i["name"] == INDEX for i in sa.inspect(op.get_bind()).get_indexes("email_outbox"))


def upgrade() -> None:
    existing = _columns()
    for name in COLUMNS:
        if name not in existing:
            op.add_column("email_outbox", sa.Column(name, sa.String(255), nullable=True))
    if not _has_index():
        op.create_index(INDEX, "email_outbox", ["message_id"])
    if sa.inspect(op.get_bind()).has_table("inbound_emails"):
        return
    op.create_table(
        "inbound_emails",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("message_key", sa.String(64), nullable=False, unique=True),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
    )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("inbound_emails"):
        op.drop_table("inbound_emails")
    if _has_index():
        op.drop_index(INDEX, table_name="email_outbox")
    existing = _columns()
    for name in COLUMNS:
        if name in existing:
            op.drop_column("email_outbox", name)
