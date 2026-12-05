"""测试夹具：真实 PostgreSQL 16 + 真实 Alembic 迁移 + 真实 FastAPI 应用，不 mock 数据库。

会话级建库并 `alembic upgrade head`；每个用例前 TRUNCATE 业务表。
时钟用 FrozenClock 注入，供「冻结时间推进」类断言使用。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Iterator

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.config import Settings  # noqa: E402
from app.db import build_session_factory, create_engine_from_url  # noqa: E402
from app.iam import StubIamProvider  # noqa: E402
from app.main import create_app  # noqa: E402
from tests.helpers import FrozenClock, TENANT_ORG, TENANT_SITE, T0  # noqa: E402

PG = {
    "host": os.environ.get("CRM_TEST_PG_HOST", "127.0.0.1"),
    "port": int(os.environ.get("CRM_TEST_PG_PORT", "55917")),
    "user": os.environ.get("CRM_TEST_PG_USER", "postgres"),
}
DB_NAME = os.environ.get("CRM_TEST_DB", "crm2898_test")
MIGRATION_DB_NAME = os.environ.get("CRM_TEST_MIG_DB", "crm2898_mig")
DATABASE_URL = f"postgresql+psycopg://{PG['user']}@{PG['host']}:{PG['port']}/{DB_NAME}"
MIGRATION_URL = f"postgresql+psycopg://{PG['user']}@{PG['host']}:{PG['port']}/{MIGRATION_DB_NAME}"

TABLES = ("crm_change_log", "crm_opportunity")


def admin_connect() -> psycopg.Connection:
    return psycopg.connect(dbname="postgres", autocommit=True,
                           host=PG["host"], port=PG["port"], user=PG["user"])


def recreate_database(name: str) -> None:
    with admin_connect() as admin, admin.cursor() as cur:
        cur.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s",
            (name,),
        )
        cur.execute(f'DROP DATABASE IF EXISTS "{name}"')
        cur.execute(f'CREATE DATABASE "{name}"')


def alembic_config(url: str) -> Config:
    config = Config(str(REPO_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    os.environ["CRM_DATABASE_URL"] = url
    return config


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    recreate_database(DB_NAME)
    command.upgrade(alembic_config(DATABASE_URL), "head")
    yield DATABASE_URL


@pytest.fixture(scope="session")
def migration_url() -> Iterator[str]:
    """迁移用例专用库：允许反复 upgrade/downgrade 而不影响其它用例。"""

    recreate_database(MIGRATION_DB_NAME)
    yield MIGRATION_URL


@pytest.fixture(scope="session")
def engine(database_url: str) -> Iterator[Engine]:
    eng = create_engine_from_url(database_url)
    yield eng
    eng.dispose()


@pytest.fixture(scope="session")
def factory(engine: Engine) -> sessionmaker[Session]:
    return build_session_factory(engine)


@pytest.fixture(autouse=True)
def clean_tables(engine: Engine) -> Iterator[None]:
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(TABLES)} CASCADE"))
    yield


@pytest.fixture()
def clock() -> FrozenClock:
    return FrozenClock(T0)


@pytest.fixture()
def session(factory: sessionmaker[Session], clock: FrozenClock) -> Iterator[Session]:
    db = factory()
    db.info.update(
        {"org_id": TENANT_ORG, "site_id": TENANT_SITE, "actor": "tester", "clock": clock}
    )
    try:
        yield db
    finally:
        db.close()


@pytest.fixture()
def settings() -> Settings:
    return Settings(
        database_url=os.environ.get("CRM_TEST_DATABASE_URL", "postgresql+psycopg://ignored"),
        default_org_id=TENANT_ORG,
        default_site_id=TENANT_SITE,
        default_actor="tester",
        iam_default_permissions=("crm.opportunity.read", "crm.opportunity.write"),
        history_page_default=20,
        history_page_max=100,
        statement_timeout_ms=8000,
        demo_endpoints_enabled=True,
    )


@pytest.fixture()
def permissions() -> dict[str, set[str]]:
    return {"tester": {"crm.opportunity.read", "crm.opportunity.write"}}


@pytest.fixture()
def app(settings: Settings, factory: sessionmaker[Session], clock: FrozenClock,
        permissions: dict[str, set[str]]):
    return create_app(
        settings=settings,
        session_factory=factory,
        clock=clock,
        permission_provider=StubIamProvider(grants=permissions),
    )


@pytest.fixture()
def client(app) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client
