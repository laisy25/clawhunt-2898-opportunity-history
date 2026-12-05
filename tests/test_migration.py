"""迁移：upgrade 建表建索引、downgrade 干净回退、可再次 upgrade。"""

from __future__ import annotations

import psycopg
import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text

from tests.conftest import PG, alembic_config


def _index_defs(url: str, table: str) -> list[str]:
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT indexdef FROM pg_indexes WHERE tablename = :t"), {"t": table}
            ).all()
        return [row[0] for row in rows]
    finally:
        engine.dispose()


def test_upgrade_creates_both_tables_and_cursor_index(migration_url: str):
    command.upgrade(alembic_config(migration_url), "head")
    engine = create_engine(migration_url)
    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert {"crm_opportunity", "crm_change_log"} <= tables
        columns = {col["name"] for col in inspector.get_columns("crm_change_log")}
        assert {
            "id", "org_id", "site_id", "created_at", "created_by", "updated_at", "deleted_at",
            "object_type", "object_id", "action", "before", "after", "field_meta", "actor",
            "reason", "operation_id",
        } <= columns
    finally:
        engine.dispose()

    defs = _index_defs(migration_url, "crm_change_log")
    assert any("created_at DESC" in d for d in defs)
    assert any("uq_crm_change_log_operation" in d and "UNIQUE" in d for d in defs)


def test_downgrade_drops_tables_and_can_upgrade_again(migration_url: str):
    cfg = alembic_config(migration_url)
    command.downgrade(cfg, "base")
    engine = create_engine(migration_url)
    try:
        tables = set(inspect(engine).get_table_names())
        assert "crm_change_log" not in tables
        assert "crm_opportunity" not in tables
    finally:
        engine.dispose()

    command.upgrade(cfg, "head")
    engine = create_engine(migration_url)
    try:
        tables = set(inspect(engine).get_table_names())
        assert {"crm_opportunity", "crm_change_log"} <= tables
    finally:
        engine.dispose()


def test_unique_operation_index_is_partial(migration_url: str):
    defs = _index_defs(migration_url, "crm_change_log")
    operation = [d for d in defs if "uq_crm_change_log_operation" in d]
    assert operation
    assert "WHERE (operation_id IS NOT NULL)" in operation[0]


def test_constraints_are_enforced(migration_url: str):
    command.upgrade(alembic_config(migration_url), "head")
    with psycopg.connect(
        dbname=migration_url.rsplit("/", 1)[-1],
        host=PG["host"],
        port=PG["port"],
        user=PG["user"],
        autocommit=True,
    ) as conn, conn.cursor() as cur:
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute(
                "INSERT INTO crm_opportunity (id, org_id, site_id, created_by, name, stage) "
                "VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), 'a', 'x', 'bogus')"
            )
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute(
                "INSERT INTO crm_opportunity "
                "(id, org_id, site_id, created_by, name, stage, expected_first_year_amount_fen) "
                "VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), 'a', 'x', "
                "'proposal', -1)"
            )
