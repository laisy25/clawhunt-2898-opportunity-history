"""crm_change_log 的写入实现：函数签名与「企业变更历史」工单约定逐字一致。

    record_change(session, object_type, object_id, action, before, after, actor,
                  reason=None, operation_id=None)

契约：
- 不自行 commit，事务由调用方（业务服务 / 请求作用域会话）掌管；
- 同一 (org_id, operation_id, object_id) 重复调用是幂等的：返回已存在的那条，
  不会写出第二条（合并重试、消息重投都安全）；
- 租户上下文（org_id / site_id）从 session.info 取，由 API 依赖注入，
  非请求场景（脚本、测试）缺省用 CRM_DEFAULT_ORG_ID / CRM_DEFAULT_SITE_ID；
- created_at 用注入时钟写，测试可冻结时间；生产由 SystemClock 给 UTC now。

上游工单合入后，本文件整体替换为上游实现即可，业务侧调用点不变
（`app/opportunity_service.py` 与 `app/tracked_fields.py` 只依赖这个签名）。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.config import DEFAULT_ORG_ID, DEFAULT_SITE_ID
from app.db import Clock, as_utc, utcnow
from app.models import CrmChangeLog

OBJECT_TYPE = "crm.opportunity"


def _tenant(session: Session) -> tuple[uuid.UUID, uuid.UUID]:
    org_id = session.info.get("org_id") or DEFAULT_ORG_ID
    site_id = session.info.get("site_id") or DEFAULT_SITE_ID
    return org_id, site_id


def _strictly_increasing(
    session: Session,
    org_id: uuid.UUID,
    object_type: str,
    object_id: uuid.UUID,
    proposed: datetime,
) -> datetime:
    """同一对象的历史时间戳严格递增（相等时 +1µs）。

    冻结时钟下连续写多条（一次更新里改了阶段又改金额、合并写两条）时间会撞；
    撞了就无法用 (created_at, id) 稳定排序，阶段历程的顺序会随机。
    这里在写入侧保证单调，读取侧就不必猜。
    """

    last = session.execute(
        select(func.max(CrmChangeLog.created_at)).where(
            CrmChangeLog.org_id == org_id,
            CrmChangeLog.object_type == object_type,
            CrmChangeLog.object_id == object_id,
        )
    ).scalar()
    if last is None:
        return proposed
    last = as_utc(last)
    if proposed > last:
        return proposed
    return last + timedelta(microseconds=1)


def record_change(
    session: Session,
    object_type: str,
    object_id: uuid.UUID,
    action: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    actor: str,
    reason: str | None = None,
    operation_id: uuid.UUID | None = None,
) -> CrmChangeLog:
    """写一条变更历史。返回落库后的行（含 id / created_at / field_meta）。"""

    org_id, site_id = _tenant(session)
    created_at = _strictly_increasing(
        session, org_id, object_type, object_id, as_utc(_clock_from(session).now())
    )
    values = {
        "id": uuid.uuid4(),
        "org_id": org_id,
        "site_id": site_id,
        "created_at": as_utc(created_at),
        "created_by": actor,
        "updated_at": as_utc(created_at),
        "deleted_at": None,
        "object_type": object_type,
        "object_id": object_id,
        "action": action,
        "before": before,
        "after": after,
        "field_meta": {},
        "actor": actor,
        "reason": reason,
        "operation_id": operation_id,
    }
    stmt = pg_insert(CrmChangeLog.__table__).values(**values)
    if operation_id is not None:
        stmt = stmt.on_conflict_do_nothing(
            index_elements=["org_id", "operation_id", "object_id"],
            index_where=text("operation_id IS NOT NULL"),
        )
    row = session.execute(stmt.returning(CrmChangeLog.__table__.c.id)).first()
    if row is not None:
        entry = session.get(CrmChangeLog, row[0])
        assert entry is not None
        return entry
    # 幂等命中：同一操作已写过，返回原记录，调用方可继续补 field_meta
    existing = session.execute(
        select(CrmChangeLog).where(
            CrmChangeLog.org_id == org_id,
            CrmChangeLog.operation_id == operation_id,
            CrmChangeLog.object_id == object_id,
        )
    ).scalar_one()
    return existing


def _clock_from(session: Session) -> Clock:
    """时钟随会话注入，避免业务层到处传参；缺省用系统时钟。"""

    clock = session.info.get("clock")
    if clock is None:
        class _Default:
            def now(self) -> datetime:
                return utcnow()

        return _Default()
    return clock
