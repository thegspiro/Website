"""Initial schema: synced content, form submissions and admin accounts.

Each table is created only if it is missing, so running this against a
database where a table already exists (a half-finished earlier attempt) does
not fail. Downgrade drops these tables and everything in them; it exists for
rolling back a fresh install, and a populated database should be backed up
with mysqldump before running it.

Revision ID: 20261210_0001
Revises:
Create Date: 2026-12-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "20261210_0001"
down_revision = None
branch_labels = None
depends_on = None

TABLE_ARGS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_unicode_ci",
}

LONGTEXT = sa.Text().with_variant(mysql.LONGTEXT(), "mysql")


def _missing(name: str) -> bool:
    return not sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _missing("content_items"):
        op.create_table(
            "content_items",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("key", sa.String(64), nullable=False, unique=True),
            sa.Column("source_path", sa.String(255), nullable=False),
            sa.Column("source_sha", sa.String(64), nullable=True),
            sa.Column("title", sa.String(255), nullable=False),
            sa.Column("body_html", LONGTEXT, nullable=False),
            sa.Column("data", sa.JSON(), nullable=True),
            sa.Column("fetched_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            **TABLE_ARGS,
        )

    if _missing("releases"):
        op.create_table(
            "releases",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("tag_name", sa.String(128), nullable=False, unique=True),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("published_at", sa.DateTime(), nullable=True),
            sa.Column("prerelease", sa.Boolean(), nullable=False),
            sa.Column("html_url", sa.String(512), nullable=False),
            sa.Column("body_html", LONGTEXT, nullable=False),
            **TABLE_ARGS,
        )

    if _missing("sync_state"):
        op.create_table(
            "sync_state",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("job", sa.String(32), nullable=False, unique=True),
            sa.Column("last_sha", sa.String(64), nullable=True),
            sa.Column("last_attempt_at", sa.DateTime(), nullable=True),
            sa.Column("last_success_at", sa.DateTime(), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            **TABLE_ARGS,
        )

    if _missing("quote_requests"):
        op.create_table(
            "quote_requests",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("department_name", sa.String(200), nullable=False),
            sa.Column("department_type", sa.String(32), nullable=False),
            sa.Column("member_count", sa.Integer(), nullable=True),
            sa.Column("location", sa.String(200), nullable=False),
            sa.Column("contact_name", sa.String(200), nullable=False),
            sa.Column("contact_role", sa.String(200), nullable=False),
            sa.Column("email", sa.String(254), nullable=False),
            sa.Column("phone", sa.String(40), nullable=False),
            sa.Column("hosting", sa.String(32), nullable=False),
            sa.Column("services", sa.JSON(), nullable=False),
            sa.Column("timeline", sa.String(200), nullable=False),
            sa.Column("message", sa.Text(), nullable=False),
            sa.Column("status", sa.String(16), nullable=False),
            sa.Column("admin_notes", sa.Text(), nullable=False),
            sa.Column("ip_hash", sa.String(64), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            **TABLE_ARGS,
        )
        op.create_index(
            "ix_quote_requests_status_created", "quote_requests", ["status", "created_at"]
        )

    if _missing("contact_messages"):
        op.create_table(
            "contact_messages",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(200), nullable=False),
            sa.Column("email", sa.String(254), nullable=False),
            sa.Column("organization", sa.String(200), nullable=False),
            sa.Column("subject", sa.String(200), nullable=False),
            sa.Column("message", sa.Text(), nullable=False),
            sa.Column("status", sa.String(16), nullable=False),
            sa.Column("admin_notes", sa.Text(), nullable=False),
            sa.Column("ip_hash", sa.String(64), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            **TABLE_ARGS,
        )
        op.create_index(
            "ix_contact_messages_status_created", "contact_messages", ["status", "created_at"]
        )

    if _missing("admin_users"):
        op.create_table(
            "admin_users",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("email", sa.String(254), nullable=False, unique=True),
            sa.Column("password_hash", sa.String(255), nullable=False),
            sa.Column("totp_secret_enc", sa.String(255), nullable=True),
            sa.Column("totp_enabled", sa.Boolean(), nullable=False),
            sa.Column("totp_last_step", sa.Integer(), nullable=True),
            sa.Column("failed_logins", sa.Integer(), nullable=False),
            sa.Column("locked_until", sa.DateTime(), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.Column("last_login_at", sa.DateTime(), nullable=True),
            **TABLE_ARGS,
        )

    if _missing("admin_sessions"):
        op.create_table(
            "admin_sessions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("admin_users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("stage", sa.String(16), nullable=False),
            sa.Column("csrf_token", sa.String(64), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.Column("expires_at", sa.DateTime(), nullable=False),
            **TABLE_ARGS,
        )

    if _missing("admin_audit_log"):
        op.create_table(
            "admin_audit_log",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("admin_users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("action", sa.String(64), nullable=False),
            sa.Column("target", sa.String(128), nullable=False),
            sa.Column("ip_hash", sa.String(64), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            **TABLE_ARGS,
        )


def downgrade() -> None:
    for name in (
        "admin_audit_log",
        "admin_sessions",
        "admin_users",
        "contact_messages",
        "quote_requests",
        "sync_state",
        "releases",
        "content_items",
    ):
        if not _missing(name):
            op.drop_table(name)
