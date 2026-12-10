from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, inspect

from tests.conftest import TABLES, run_alembic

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
