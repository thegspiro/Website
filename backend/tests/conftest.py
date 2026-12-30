"""Test setup.

Unit tests run anywhere. Tests marked `integration` need a MySQL 8 database
and a Redis server, named by TEST_DATABASE_URL (mysql+aiomysql://...) and
TEST_REDIS_URL; they are skipped when those are unset. CI provides both.
"""

from __future__ import annotations

import base64
import os
import subprocess
import sys
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent

_test_db = os.environ.get("TEST_DATABASE_URL", "")
_test_redis = os.environ.get("TEST_REDIS_URL", "")
HAS_SERVICES = bool(_test_db and _test_redis)

os.environ.update(
    {
        "ENVIRONMENT": "test",
        "DATABASE_URL": _test_db or "mysql+aiomysql://unused:unused@127.0.0.1:1/unused",
        "DATABASE_URL_SYNC": (
            _test_db or "mysql+pymysql://unused:unused@127.0.0.1:1/unused"
        ).replace("+aiomysql", "+pymysql"),
        "REDIS_URL": _test_redis or "redis://127.0.0.1:1/0",
        "SECRET_KEY": base64.b64encode(b"s" * 32).decode(),
        "ENCRYPTION_KEY": base64.b64encode(b"e" * 32).decode(),
        "COOKIE_SECURE": "false",
        "TRUST_CLOUDFLARE_HEADERS": "true",
        "HELP_DIR": tempfile.mkdtemp(prefix="help-"),
        "ATTACHMENTS_DIR": tempfile.mkdtemp(prefix="attachments-"),
        "TURNSTILE_SECRET_KEY": "",
        "FORM_RATE_LIMIT_PER_HOUR": "3",
        "LOGIN_RATE_LIMIT_PER_15MIN": "20",
    }
)

TABLES = (
    "department_notes",
    "price_items",
    "follow_ups",
    "customer_passkeys",
    "admin_passkeys",
    "inbound_emails",
    "inquiry_replies",
    "ticket_ratings",
    "ticket_attachments",
    "quote_items",
    "quotes",
    "email_outbox",
    "ticket_notes",
    "time_entries",
    "hour_blocks",
    "canned_replies",
    "response_targets",
    "ticket_categories",
    "ticket_messages",
    "tickets",
    "customer_audit_log",
    "customer_sessions",
    "customer_invites",
    "customer_users",
    "departments",
    "admin_audit_log",
    "admin_sessions",
    "admin_users",
    "contact_messages",
    "quote_requests",
    "sync_state",
    "releases",
    "content_items",
)
# Tables each migration adds, in the order TABLES lists them.
NOTE_TABLES = TABLES[:1]
PRICE_TABLES = TABLES[1:2]
FOLLOW_UP_TABLES = TABLES[2:3]
PASSKEY_TABLES = TABLES[3:5]
INQUIRY_TABLES = TABLES[5:7]
RATING_TABLES = TABLES[7:8]
ATTACHMENT_TABLES = TABLES[8:9]
QUOTE_TABLES = TABLES[9:11]
EMAIL_TABLES = TABLES[11:12]
TOOLS_TABLES = TABLES[12:18]
PORTAL_TABLES = TABLES[18:25]


def starting_categories() -> tuple[tuple[str, str], ...]:
    """The categories the ticket tools migration fills in, read from it."""
    import importlib.util

    path = BACKEND / "alembic" / "versions" / "20261211_0003_ticket_tools.py"
    spec = importlib.util.spec_from_file_location("ticket_tools_migration", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.STARTING_CATEGORIES


def run_alembic(*args: str) -> None:
    subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND,
        env=os.environ.copy(),
        check=True,
        capture_output=True,
    )


@pytest.fixture(scope="session")
def migrated() -> None:
    if not HAS_SERVICES:
        pytest.skip("TEST_DATABASE_URL and TEST_REDIS_URL are not set")
    run_alembic("upgrade", "head")


@pytest.fixture
async def db(migrated: None) -> AsyncIterator[None]:
    from sqlalchemy import text

    from app.db import get_sessionmaker
    from app.ratelimit import get_redis

    async with get_sessionmaker()() as session:
        await session.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        for table in TABLES:
            await session.execute(text(f"DELETE FROM {table}"))
        # Every test starts with the categories a fresh install has.
        for order, (key, label) in enumerate(starting_categories(), start=1):
            await session.execute(
                text(
                    "INSERT INTO ticket_categories (`key`, label, sort_order, is_active)"
                    " VALUES (:key, :label, :order, 1)"
                ),
                {"key": key, "label": label, "order": order},
            )
        await session.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
        await session.commit()
    await get_redis().flushdb()
    yield


@pytest.fixture
async def client(db: None) -> AsyncIterator[object]:
    import httpx

    from app.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver", follow_redirects=False
    ) as http:
        yield http


@pytest.fixture
def help_dir() -> Path:
    from app.config import get_settings

    return Path(get_settings().help_dir)
