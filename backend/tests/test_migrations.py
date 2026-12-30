from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, inspect

from tests.conftest import (
    ATTACHMENT_TABLES,
    EMAIL_TABLES,
    FOLLOW_UP_TABLES,
    INQUIRY_TABLES,
    NOTE_TABLES,
    PASSKEY_TABLES,
    PORTAL_TABLES,
    PRICE_TABLES,
    QUOTE_TABLES,
    RATING_TABLES,
    TABLES,
    TOOLS_TABLES,
    run_alembic,
    starting_categories,
)

pytestmark = pytest.mark.integration


def _tables() -> set[str]:
    engine = create_engine(os.environ["DATABASE_URL_SYNC"])
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_upgrade_is_idempotent_and_downgrade_round_trips(migrated: None) -> None:
    run_alembic("upgrade", "head")
    assert set(TABLES) <= _tables()

    run_alembic("downgrade", "base")
    assert not (set(TABLES) & _tables())

    run_alembic("upgrade", "head")
    assert set(TABLES) <= _tables()


def test_upgrade_tolerates_tables_that_already_exist(migrated: None) -> None:
    # Simulate a half-finished earlier run: tables exist but Alembic has no
    # record of the revision.
    engine = create_engine(os.environ["DATABASE_URL_SYNC"])
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("DELETE FROM alembic_version")
    finally:
        engine.dispose()
    run_alembic("upgrade", "head")
    assert set(TABLES) <= _tables()


def test_portal_downgrade_keeps_phase_1_tables_and_rows(migrated: None) -> None:
    engine = create_engine(os.environ["DATABASE_URL_SYNC"])
    try:
        run_alembic("upgrade", "head")
        with engine.begin() as conn:
            conn.exec_driver_sql("DELETE FROM contact_messages")
            conn.exec_driver_sql(
                "INSERT INTO contact_messages (name, email, organization, subject, message,"
                " status, admin_notes, ip_hash) VALUES ('A', 'a@example.org', '', 'S', 'M',"
                " 'new', '', '')"
            )
        run_alembic("downgrade", "20261210_0001")
        remaining = _tables()
        assert not (
            set(
                PORTAL_TABLES
                + TOOLS_TABLES
                + EMAIL_TABLES
                + QUOTE_TABLES
                + ATTACHMENT_TABLES
                + RATING_TABLES
                + INQUIRY_TABLES
                + PASSKEY_TABLES
                + FOLLOW_UP_TABLES
                + PRICE_TABLES
                + NOTE_TABLES
            )
            & remaining
        )
        assert (
            set(TABLES)
            - set(
                PORTAL_TABLES
                + TOOLS_TABLES
                + EMAIL_TABLES
                + QUOTE_TABLES
                + ATTACHMENT_TABLES
                + RATING_TABLES
                + INQUIRY_TABLES
                + PASSKEY_TABLES
                + FOLLOW_UP_TABLES
                + PRICE_TABLES
                + NOTE_TABLES
            )
            <= remaining
        )
        with engine.connect() as conn:
            count = conn.exec_driver_sql("SELECT COUNT(*) FROM contact_messages").scalar_one()
        assert count == 1
        run_alembic("upgrade", "head")
        assert set(PORTAL_TABLES) <= _tables()
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql("DELETE FROM contact_messages")
        engine.dispose()


def _columns(table: str) -> set[str]:
    engine = create_engine(os.environ["DATABASE_URL_SYNC"])
    try:
        return {c["name"] for c in inspect(engine).get_columns(table)}
    finally:
        engine.dispose()


def test_ticket_tools_migration_keeps_rows_and_backfills_the_clock(migrated: None) -> None:
    engine = create_engine(os.environ["DATABASE_URL_SYNC"])
    try:
        run_alembic("downgrade", "20261211_0002")
        assert not (
            set(TOOLS_TABLES + EMAIL_TABLES + QUOTE_TABLES + ATTACHMENT_TABLES + RATING_TABLES)
            & _tables()
        )
        assert "priority" not in _columns("tickets")
        with engine.begin() as conn:
            conn.exec_driver_sql("DELETE FROM departments")
            conn.exec_driver_sql(
                "INSERT INTO departments (id, name, department_type, location, hosting,"
                " admin_notes) VALUES (900, 'Old FD', 'volunteer', '', 'unknown', '')"
            )
            conn.exec_driver_sql(
                "INSERT INTO tickets (id, department_id, subject, status, last_activity_at)"
                " VALUES (901, 900, 'Waiting', 'waiting_on_us', '2026-12-01 10:00:00'),"
                " (902, 900, 'Answered', 'waiting_on_customer', '2026-12-02 10:00:00')"
            )
        run_alembic("upgrade", "head")
        run_alembic("upgrade", "head")
        with engine.connect() as conn:
            rows = conn.exec_driver_sql(
                "SELECT id, priority, category, assignee_id, waiting_since FROM tickets"
                " WHERE department_id = 900 ORDER BY id"
            ).all()
            dept = conn.exec_driver_sql(
                "SELECT plan_name, logbook_version, plan_renews_on FROM departments"
                " WHERE id = 900"
            ).one()
        assert [tuple(r[:4]) for r in rows] == [(901, "P3", "", None), (902, "P3", "", None)]
        assert str(rows[0][4]) == "2026-12-01 10:00:00"
        assert rows[1][4] is None
        assert tuple(dept) == ("", "", None)
        with engine.connect() as conn:
            seeded = conn.exec_driver_sql(
                "SELECT `key`, label FROM ticket_categories ORDER BY sort_order"
            ).all()
        assert [tuple(r) for r in seeded] == list(starting_categories())
        assert len(seeded) == 7
        assert set(TOOLS_TABLES) <= _tables()

        run_alembic("downgrade", "20261211_0002")
        with engine.connect() as conn:
            count = conn.exec_driver_sql(
                "SELECT COUNT(*) FROM tickets WHERE department_id = 900"
            ).scalar_one()
        assert count == 2
        run_alembic("upgrade", "head")
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql("DELETE FROM tickets WHERE department_id = 900")
            conn.exec_driver_sql("DELETE FROM departments WHERE id = 900")
        engine.dispose()


def test_ratings_migration_round_trips_and_keeps_tickets(migrated: None) -> None:
    engine = create_engine(os.environ["DATABASE_URL_SYNC"])
    try:
        run_alembic("upgrade", "head")
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO departments (id, name, department_type, location, hosting,"
                " admin_notes) VALUES (910, 'Rated FD', 'volunteer', '', 'unknown', '')"
            )
            conn.exec_driver_sql(
                "INSERT INTO tickets (id, department_id, subject, status)"
                " VALUES (911, 910, 'Done', 'closed')"
            )
            conn.exec_driver_sql("INSERT INTO ticket_ratings (ticket_id, score) VALUES (911, 5)")
            with pytest.raises(Exception):
                with conn.begin_nested():
                    conn.exec_driver_sql(
                        "INSERT INTO ticket_ratings (ticket_id, score) VALUES (911, 4)"
                    )
        run_alembic("downgrade", "20261212_0006")
        assert not (set(RATING_TABLES) & _tables())
        with engine.connect() as conn:
            assert (
                conn.exec_driver_sql("SELECT COUNT(*) FROM tickets WHERE id = 911").scalar_one()
                == 1
            )
        run_alembic("upgrade", "head")
        assert set(RATING_TABLES) <= _tables()
        with engine.begin() as conn:
            with pytest.raises(Exception):
                with conn.begin_nested():
                    conn.exec_driver_sql(
                        "INSERT INTO ticket_ratings (ticket_id, score) VALUES (911, 6)"
                    )
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql("DELETE FROM tickets WHERE id = 911")
            conn.exec_driver_sql("DELETE FROM departments WHERE id = 910")
        engine.dispose()


def _ticket_columns() -> set[str]:
    engine = create_engine(os.environ["DATABASE_URL_SYNC"])
    try:
        return {column["name"] for column in inspect(engine).get_columns("tickets")}
    finally:
        engine.dispose()


def test_reminder_migration_round_trips_and_keeps_tickets(migrated: None) -> None:
    engine = create_engine(os.environ["DATABASE_URL_SYNC"])
    try:
        run_alembic("upgrade", "head")
        assert {"reminded_at", "reminder_email_id"} <= _ticket_columns()
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO departments (id, name, department_type, location, hosting,"
                " admin_notes) VALUES (920, 'Reminded FD', 'volunteer', '', 'unknown', '')"
            )
            conn.exec_driver_sql(
                "INSERT INTO tickets (id, department_id, subject, status, reminded_at)"
                " VALUES (921, 920, 'Quiet', 'waiting_on_customer', '2026-12-01 10:00:00')"
            )
        run_alembic("downgrade", "20261212_0007")
        assert not ({"reminded_at", "reminder_email_id"} & _ticket_columns())
        with engine.connect() as conn:
            assert (
                conn.exec_driver_sql("SELECT status FROM tickets WHERE id = 921").scalar_one()
                == "waiting_on_customer"
            )
        run_alembic("upgrade", "head")
        run_alembic("upgrade", "head")
        assert {"reminded_at", "reminder_email_id"} <= _ticket_columns()
        with engine.connect() as conn:
            assert (
                conn.exec_driver_sql("SELECT reminded_at FROM tickets WHERE id = 921").scalar_one()
                is None
            )
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql("DELETE FROM tickets WHERE id = 921")
            conn.exec_driver_sql("DELETE FROM departments WHERE id = 920")
        engine.dispose()


def test_passkey_migration_round_trips_and_keeps_accounts(migrated: None) -> None:
    engine = create_engine(os.environ["DATABASE_URL_SYNC"])
    try:
        run_alembic("upgrade", "head")
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO admin_users (id, email, password_hash, totp_enabled, failed_logins,"
                " is_active) VALUES (930, 'keep@example.org', 'x', 1, 0, 1)"
            )
            conn.exec_driver_sql(
                "INSERT INTO admin_passkeys (user_id, credential_id, public_key, name)"
                " VALUES (930, 'id', 'key', 'Phone')"
            )
        run_alembic("downgrade", "20261224_0010")
        assert not (set(PASSKEY_TABLES) & _tables())
        with engine.connect() as conn:
            kept = conn.exec_driver_sql("SELECT email FROM admin_users WHERE id = 930")
            assert kept.scalar_one() == "keep@example.org"
        run_alembic("upgrade", "head")
        assert set(PASSKEY_TABLES) <= _tables()
        # Deleting an account takes its passkeys with it.
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO admin_passkeys (user_id, credential_id, public_key, name)"
                " VALUES (930, 'id', 'key', 'Phone')"
            )
            conn.exec_driver_sql("DELETE FROM admin_users WHERE id = 930")
            left = conn.exec_driver_sql("SELECT COUNT(*) FROM admin_passkeys").scalar_one()
        assert left == 0
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql("DELETE FROM admin_users WHERE id = 930")
        engine.dispose()


def test_follow_up_migration_round_trips_and_keeps_departments(migrated: None) -> None:
    engine = create_engine(os.environ["DATABASE_URL_SYNC"])
    insert = "INSERT INTO follow_ups (department_id, due_on) VALUES (940, '2026-12-31')"
    try:
        run_alembic("upgrade", "head")
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO departments (id, name, department_type, location, hosting,"
                " admin_notes) VALUES (940, 'Followed FD', 'volunteer', '', 'unknown', '')"
            )
            conn.exec_driver_sql(insert)
        run_alembic("downgrade", "20261225_0011")
        assert not (set(FOLLOW_UP_TABLES) & _tables())
        run_alembic("upgrade", "head")
        with engine.begin() as conn:
            conn.exec_driver_sql(insert)
            conn.exec_driver_sql("DELETE FROM departments WHERE id = 940")
            left = conn.exec_driver_sql("SELECT COUNT(*) FROM follow_ups").scalar_one()
        assert left == 0
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql("DELETE FROM departments WHERE id = 940")
        engine.dispose()


def test_sales_migration_round_trips_and_keeps_quotes(migrated: None) -> None:
    engine = create_engine(os.environ["DATABASE_URL_SYNC"])
    try:
        run_alembic("downgrade", "20261230_0012")
        assert "quote_request_id" not in _columns("quotes")
        assert "source" not in _columns("quote_requests")
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO departments (id, name, department_type, location, hosting,"
                " admin_notes) VALUES (950, 'Sold FD', 'volunteer', '', 'unknown', '')"
            )
            conn.exec_driver_sql(
                "INSERT INTO quotes (id, department_id, title, status, note, total_cents)"
                " VALUES (951, 950, 'Setup', 'sent', '', 100)"
            )
            conn.exec_driver_sql(
                "INSERT INTO quote_requests (id, department_name, department_type, location,"
                " contact_name, contact_role, email, phone, hosting, services, timeline, message,"
                " status, admin_notes, ip_hash) VALUES (952, 'Sold FD', '', '', 'A', '',"
                " 'a@example.org', '', '', '[]', '', '', 'new', '', '')"
            )
        run_alembic("upgrade", "head")
        run_alembic("upgrade", "head")
        with engine.begin() as conn:
            source = conn.exec_driver_sql("SELECT source FROM quote_requests WHERE id = 952")
            assert source.scalar_one() == "website"
            conn.exec_driver_sql("UPDATE quotes SET quote_request_id = 952 WHERE id = 951")
            # Deleting a request leaves its quotes, on their own.
            conn.exec_driver_sql("DELETE FROM quote_requests WHERE id = 952")
            left = conn.exec_driver_sql("SELECT quote_request_id FROM quotes WHERE id = 951")
            assert left.scalar_one() is None
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql("DELETE FROM quote_requests WHERE id = 952")
            conn.exec_driver_sql("DELETE FROM departments WHERE id = 950")
        engine.dispose()


def test_lost_reason_migration_round_trips(migrated: None) -> None:
    added = {"lost_reason", "lost_note"}
    run_alembic("downgrade", "20261230_0013")
    assert not (added & (_columns("quotes") | _columns("quote_requests")))
    run_alembic("upgrade", "head")
    assert added <= _columns("quotes") and added <= _columns("quote_requests")


def test_price_list_migration_round_trips_and_keeps_items(migrated: None) -> None:
    engine = create_engine(os.environ["DATABASE_URL_SYNC"])
    try:
        run_alembic("downgrade", "20261230_0014")
        assert not (set(PRICE_TABLES) & _tables())
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO departments (id, name, department_type, location, hosting,"
                " admin_notes) VALUES (960, 'Priced FD', 'volunteer', '', 'unknown', '')"
            )
            conn.exec_driver_sql(
                "INSERT INTO quotes (id, department_id, title, status, note, total_cents)"
                " VALUES (961, 960, 'Setup', 'sent', '', 100)"
            )
            conn.exec_driver_sql(
                "INSERT INTO quote_items (quote_id, position, kind, description, quantity,"
                " unit_cents, line_cents) VALUES (961, 0, 'service', 'Setup', 1, 100, 100)"
            )
        run_alembic("upgrade", "head")
        with engine.connect() as conn:
            billing = conn.exec_driver_sql("SELECT billing FROM quote_items WHERE quote_id = 961")
            assert billing.scalar_one() == "once"
        assert set(PRICE_TABLES) <= _tables()
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql("DELETE FROM departments WHERE id = 960")
        engine.dispose()


def test_department_notes_migration_round_trips(migrated: None) -> None:
    before = _tables()
    run_alembic("downgrade", "20261230_0015")
    assert before - _tables() == set(NOTE_TABLES)
    run_alembic("upgrade", "head")
    assert _tables() == before
