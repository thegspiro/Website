"""Link quotes to the request they answer, and note where a lead came from.

Adds two columns and changes no existing values: earlier quotes stay unlinked
and earlier requests count as sent through the website, which they were.
Downgrade drops both columns.

Revision ID: 20261230_0013
Revises: 20261230_0012
Create Date: 2026-12-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261230_0013"
down_revision = "20261230_0012"
branch_labels = None
depends_on = None

FK = "fk_quotes_quote_request"


def _has_column(table: str, column: str) -> bool:
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _has_fk() -> bool:
    return any(k.get("name") == FK for k in sa.inspect(op.get_bind()).get_foreign_keys("quotes"))


def upgrade() -> None:
    if not _has_column("quotes", "quote_request_id"):
        op.add_column("quotes", sa.Column("quote_request_id", sa.Integer(), nullable=True))
    if not _has_fk():
        op.create_foreign_key(
            FK, "quotes", "quote_requests", ["quote_request_id"], ["id"], ondelete="SET NULL"
        )
    if not _has_column("quote_requests", "source"):
        op.add_column(
            "quote_requests",
            sa.Column("source", sa.String(16), nullable=False, server_default="website"),
        )


def downgrade() -> None:
    if _has_column("quote_requests", "source"):
        op.drop_column("quote_requests", "source")
    if _has_fk():
        op.drop_constraint(FK, "quotes", type_="foreignkey")
    if _has_column("quotes", "quote_request_id"):
        op.drop_column("quotes", "quote_request_id")
