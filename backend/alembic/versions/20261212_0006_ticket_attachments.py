"""Ticket attachments: one row per file attached to a ticket message.

Adds one table; nothing existing changes. The files themselves are on the
attachments volume. Downgrade drops the table but leaves the files on disk;
delete the volume's contents by hand if you mean to remove them.

Revision ID: 20261212_0006
Revises: 20261212_0005
Create Date: 2026-12-12
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261212_0006"
down_revision = "20261212_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("ticket_attachments"):
        return
    op.create_table(
        "ticket_attachments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "ticket_id",
            sa.Integer(),
            sa.ForeignKey("tickets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "message_id",
            sa.Integer(),
            sa.ForeignKey("ticket_messages.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("storage_key", sa.String(32), nullable=False, unique=True),
        sa.Column("filename", sa.String(160), nullable=False),
        sa.Column("content_type", sa.String(100), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Index("ix_ticket_attachments_message", "message_id"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
    )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("ticket_attachments"):
        op.drop_table("ticket_attachments")
