"""数据库装配：生产 PostgreSQL 16，测试跑同一套真库迁移，不用 SQLite 顶替。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Protocol, runtime_checkable

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    """所有业务表的公共元数据。"""


def utcnow() -> datetime:
    """统一用带时区的 UTC 时间，避免各库默认值不一致。"""

    return datetime.now(timezone.utc)


def new_id() -> uuid.UUID:
    return uuid.uuid4()


@runtime_checkable
class Clock(Protocol):
    """可注入时钟：production 用 SystemClock，测试用 FrozenClock 冻结时间。"""

    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return utcnow()


def create_engine_from_url(url: str, *, echo: bool = False):
    kwargs: dict[str, object] = {
        "echo": echo,
        "pool_pre_ping": True,
        "pool_size": 5,
        "max_overflow": 5,
        "pool_recycle": 1800,
        # 统一 UTC：timestamptz 读回来始终是 aware UTC，days_in_stage 不会随机器时区漂
        "connect_args": {"options": "-c timezone=UTC"},
    }
    return create_engine(url, **kwargs)


def build_session_factory(engine) -> sessionmaker[Session]:
    # expire_on_commit=False：写入后序列化不用再触发隐式 SELECT
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False, future=True)


def to_iso(value: datetime | None) -> str | None:
    """统一输出 UTC ISO8601（Z 结尾），前端与测试都按字面比对。"""

    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
