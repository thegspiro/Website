"""Ticket and customer tools: priority, response targets, internal notes,
canned replies, time tracking, purchased hours and ticket categories.

Adds columns to departments and tickets and six new tables. New columns
have server defaults or allow NULL, so existing rows stay valid: existing
tickets become priority P3 with no category or assignee, and tickets
already waiting on support get waiting_since set from their last activity.
Every step checks first, so a re-run after a half-finished attempt does not
fail.

ticket_categories starts with the seven categories approved for launch;
admins add, rename and hide them afterwards.

Downgrade drops the six new tables and the added columns, which deletes
the notes, canned replies, time entries, hour blocks, response targets, categories and
the plan, version, priority, category and assignee values; tickets,
messages and departments themselves are kept. Back up with mysqldump first.

Revision ID: 20261211_0003
Revises: 20261211_0002
Create Date: 2026-12-11
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261211_0003"
down_revision = "20261211_0002"
branch_labels = None
depends_on = None

TABLE_ARGS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_unicode_ci",
}

NEW_TABLES = (
    "ticket_notes",
    "canned_replies",
    "time_entries",
    "hour_blocks",
    "response_targets",
    "ticket_categories",
)
# Written out here, not imported: a migration must not change when the app does.
STARTING_CATEGORIES = (
    ("install", "Install"),
    ("upgrade", "Upgrade"),
    ("problem", "Something broken"),
    ("how_to", "How do I…"),
    ("data_import", "Moving records in"),
    ("training", "Training"),
    ("other", "Other"),
)
ASSIGNEE_FK = "fk_tickets_assignee_id_admin_users"

DEPARTMENT_COLUMNS = (
    sa.Column("logbook_version", sa.String(40), server_default="", nullable=False),
    sa.Column("plan_name", sa.String(100), server_default="", nullable=False),
    sa.Column("plan_renews_on", sa.Date(), nullable=True),
)
TICKET_COLUMNS = (
    sa.Column("priority", sa.String(2), server_default="P3", nullable=False),
    sa.Column("category", sa.String(32), server_default="", nullable=False),
    sa.Column("assignee_id", sa.Integer(), nullable=True),
    sa.Column("waiting_since", sa.DateTime(), nullable=True),
)


def _inspector() -> sa.Inspector:
    return sa.inspect(op.get_bind())


def _missing(name: str) -> bool:
    return not _inspector().has_table(name)


def _columns(table: str) -> set[str]:
    return {c["name"] for c in _inspector().get_columns(table)}


def _add_columns(table: str, columns: tuple[sa.Column, ...]) -> None:
    present = _columns(table)
    for column in columns:
        if column.name not in present:
            op.add_column(table, column.copy())


def upgrade() -> None:
    _add_columns("departments", DEPARTMENT_COLUMNS)
    _add_columns("tickets", TICKET_COLUMNS)
    fks = {fk["name"] for fk in _inspector().get_foreign_keys("tickets")}
    if ASSIGNEE_FK not in fks:
        op.create_foreign_key(
            ASSIGNEE_FK, "tickets", "admin_users", ["assignee_id"], ["id"], ondelete="SET NULL"
        )
    indexes = {ix["name"] for ix in _inspector().get_indexes("tickets")}
    if "ix_tickets_waiting" not in indexes:
        op.create_index("ix_tickets_waiting", "tickets", ["waiting_since"])
    # Tickets already waiting on support start their clock at their last
    # activity, the closest record of when the department last wrote.
    op.execute(
        "UPDATE tickets SET waiting_since = last_activity_at "
        "WHERE waiting_since IS NULL AND status IN ('new', 'waiting_on_us')"
    )

    if _missing("ticket_notes"):
        op.create_table(
            "ticket_notes",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "ticket_id",
                sa.Integer(),
                sa.ForeignKey("tickets.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "admin_user_id",
                sa.Integer(),
                sa.ForeignKey("admin_users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("body", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.Index("ix_ticket_notes_ticket", "ticket_id", "id"),
            **TABLE_ARGS,
        )
    if _missing("canned_replies"):
        op.create_table(
            "canned_replies",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("title", sa.String(120), nullable=False, unique=True),
            sa.Column("body", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            **TABLE_ARGS,
        )
    if _missing("time_entries"):
        op.create_table(
            "time_entries",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "ticket_id",
                sa.Integer(),
                sa.ForeignKey("tickets.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "admin_user_id",
                sa.Integer(),
                sa.ForeignKey("admin_users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("minutes", sa.Integer(), nullable=False),
            sa.Column("work_date", sa.Date(), nullable=False),
            sa.Column("billable", sa.Boolean(), nullable=False),
            sa.Column("note", sa.String(255), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.Index("ix_time_entries_ticket", "ticket_id"),
            **TABLE_ARGS,
        )
    if _missing("hour_blocks"):
        op.create_table(
            "hour_blocks",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "department_id",
                sa.Integer(),
                sa.ForeignKey("departments.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("minutes", sa.Integer(), nullable=False),
            sa.Column("purchased_on", sa.Date(), nullable=False),
            sa.Column("note", sa.String(255), nullable=False),
            sa.Column(
                "created_by",
                sa.Integer(),
                sa.ForeignKey("admin_users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.Index("ix_hour_blocks_department", "department_id"),
            **TABLE_ARGS,
        )
    if _missing("response_targets"):
        op.create_table(
            "response_targets",
            sa.Column("priority", sa.String(2), primary_key=True),
            sa.Column("hours", sa.Integer(), nullable=False),
            **TABLE_ARGS,
        )
    if _missing("ticket_categories"):
        categories = op.create_table(
            "ticket_categories",
            sa.Column("key", sa.String(32), primary_key=True),
            sa.Column("label", sa.String(60), nullable=False, unique=True),
            sa.Column("sort_order", sa.Integer(), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            **TABLE_ARGS,
        )
        op.bulk_insert(
            categories,
            [
                {"key": key, "label": label, "sort_order": i, "is_active": True}
                for i, (key, label) in enumerate(STARTING_CATEGORIES, start=1)
            ],
        )


def downgrade() -> None:
    for name in NEW_TABLES:
        if not _missing(name):
            op.drop_table(name)
    fks = {fk["name"] for fk in _inspector().get_foreign_keys("tickets")}
    if ASSIGNEE_FK in fks:
        op.drop_constraint(ASSIGNEE_FK, "tickets", type_="foreignkey")
    indexes = {ix["name"] for ix in _inspector().get_indexes("tickets")}
    if "ix_tickets_waiting" in indexes:
        op.drop_index("ix_tickets_waiting", table_name="tickets")
    for table, columns in (("tickets", TICKET_COLUMNS), ("departments", DEPARTMENT_COLUMNS)):
        present = _columns(table)
        for column in columns:
            if column.name in present:
                op.drop_column(table, column.name)
