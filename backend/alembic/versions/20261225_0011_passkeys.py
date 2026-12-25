"""Passkeys for admins and department contacts.

Adds two tables, one per kind of account, and changes nothing that exists.
Downgrade drops them; everyone can still sign in with their password and
authenticator code.

Revision ID: 20261225_0011
Revises: 20261224_0010
Create Date: 2026-12-25
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261225_0011"
down_revision = "20261224_0010"
branch_labels = None
depends_on = None

# Table, and the table of accounts it belongs to.
TABLES = (("admin_passkeys", "admin_users"), ("customer_passkeys", "customer_users"))


def upgrade() -> None:
    for table, accounts in TABLES:
        if sa.inspect(op.get_bind()).has_table(table):
            continue
        op.create_table(
            table,
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey(f"{accounts}.id", ondelete="CASCADE"),
                nullable=False,
                index=True,
            ),
            sa.Column("credential_id", sa.VARBINARY(1023), nullable=False, unique=True),
            sa.Column("public_key", sa.LargeBinary(), nullable=False),
            sa.Column("sign_count", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("name", sa.String(80), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.Column("last_used_at", sa.DateTime(), nullable=True),
            mysql_engine="InnoDB",
            mysql_charset="utf8mb4",
            mysql_collate="utf8mb4_unicode_ci",
        )


def downgrade() -> None:
    for table, _ in reversed(TABLES):
        if sa.inspect(op.get_bind()).has_table(table):
            op.drop_table(table)
