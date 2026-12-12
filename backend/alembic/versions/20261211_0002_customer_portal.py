"""Customer portal: departments, contacts, invites, sessions and tickets.

Adds new tables only; no existing table or row is changed. Each table is
created only if it is missing, so a re-run after a half-finished attempt
does not fail. Downgrade drops these seven tables and everything in them
(customer accounts and tickets), leaving the Phase 1 tables untouched; back
up with mysqldump before running it on a populated database.

Revision ID: 20261211_0002
Revises: 20261210_0001
Create Date: 2026-12-11
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261211_0002"
down_revision = "20261210_0001"
branch_labels = None
depends_on = None

TABLE_ARGS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_unicode_ci",
}

# Children first, so the downgrade never trips a foreign key.
NEW_TABLES = (
    "ticket_messages",
    "tickets",
    "customer_audit_log",
    "customer_sessions",
    "customer_invites",
    "customer_users",
    "departments",
)


def _missing(name: str) -> bool:
    return not sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _missing("departments"):
        op.create_table(
            "departments",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(200), nullable=False),
            sa.Column("department_type", sa.String(32), nullable=False),
            sa.Column("location", sa.String(200), nullable=False),
            sa.Column("hosting", sa.String(32), nullable=False),
            sa.Column("admin_notes", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            **TABLE_ARGS,
        )

    if _missing("customer_users"):
        op.create_table(
            "customer_users",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "department_id",
                sa.Integer(),
                sa.ForeignKey("departments.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("name", sa.String(200), nullable=False),
            sa.Column("email", sa.String(254), nullable=False, unique=True),
            sa.Column("role", sa.String(200), nullable=False),
            sa.Column("phone", sa.String(40), nullable=False),
            sa.Column("is_primary", sa.Boolean(), nullable=False),
            sa.Column("password_hash", sa.String(255), nullable=True),
            sa.Column("totp_secret_enc", sa.String(255), nullable=True),
            sa.Column("totp_enabled", sa.Boolean(), nullable=False),
            sa.Column("totp_last_step", sa.Integer(), nullable=True),
            sa.Column("failed_logins", sa.Integer(), nullable=False),
            sa.Column("locked_until", sa.DateTime(), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.Column("last_login_at", sa.DateTime(), nullable=True),
            sa.Index("ix_customer_users_department", "department_id"),
            **TABLE_ARGS,
        )

    if _missing("customer_invites"):
        op.create_table(
            "customer_invites",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("customer_users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "created_by",
                sa.Integer(),
                sa.ForeignKey("admin_users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.Column("expires_at", sa.DateTime(), nullable=False),
            sa.Column("used_at", sa.DateTime(), nullable=True),
            sa.Column("totp_secret_enc", sa.String(255), nullable=True),
            **TABLE_ARGS,
        )

    if _missing("customer_sessions"):
        op.create_table(
            "customer_sessions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("customer_users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("stage", sa.String(16), nullable=False),
            sa.Column("csrf_token", sa.String(64), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.Column("expires_at", sa.DateTime(), nullable=False),
            **TABLE_ARGS,
        )

    if _missing("customer_audit_log"):
        op.create_table(
            "customer_audit_log",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("customer_users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("action", sa.String(64), nullable=False),
            sa.Column("target", sa.String(128), nullable=False),
            sa.Column("ip_hash", sa.String(64), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            **TABLE_ARGS,
        )

    if _missing("tickets"):
        op.create_table(
            "tickets",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "department_id",
                sa.Integer(),
                sa.ForeignKey("departments.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "opened_by",
                sa.Integer(),
                sa.ForeignKey("customer_users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("subject", sa.String(200), nullable=False),
            sa.Column("status", sa.String(24), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.Column(
                "last_activity_at", sa.DateTime(), server_default=sa.func.now(), nullable=False
            ),
            sa.Index("ix_tickets_department_activity", "department_id", "last_activity_at"),
            sa.Index("ix_tickets_status_activity", "status", "last_activity_at"),
            **TABLE_ARGS,
        )

    if _missing("ticket_messages"):
        op.create_table(
            "ticket_messages",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "ticket_id",
                sa.Integer(),
                sa.ForeignKey("tickets.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("author_type", sa.String(16), nullable=False),
            sa.Column(
                "customer_user_id",
                sa.Integer(),
                sa.ForeignKey("customer_users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "admin_user_id",
                sa.Integer(),
                sa.ForeignKey("admin_users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("body", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.Index("ix_ticket_messages_ticket", "ticket_id", "id"),
            **TABLE_ARGS,
        )


def downgrade() -> None:
    for name in NEW_TABLES:
        if not _missing(name):
            op.drop_table(name)
