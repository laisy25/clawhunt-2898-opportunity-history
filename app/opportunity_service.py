"""商机写服务：建单、字段更新、合并——每次写都留痕到 crm_change_log。

所有入口都走 `_write_entry`，保证：
- before/after 只含真正变化的字段，值统一 JSON 形态；
- 金额变化时附带 field_meta.significant（见 tracked_fields.amount_significance）；
- 同一操作（operation_id）重试幂等。
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.change_log import OBJECT_TYPE, record_change
from app.db import Clock
from app.errors import MergeTargetInvalid, OpportunityNotFound
from app.models import STAGES, CrmChangeLog, CrmOpportunity
from app.stage_order import change_kind
from app.tracked_fields import (
    FIELD_BY_NAME,
    build_field_meta,
    diff,
    snapshot,
    to_json_value,
    validate_payload,
)


def _apply(session: Session, opportunity: CrmOpportunity, orm_updates: dict[str, Any],
           actor: str, clock: Clock) -> None:
    for name, value in orm_updates.items():
        setattr(opportunity, name, value)
    opportunity.updated_at = clock.now()
    session.flush()


def _write_entry(
    session: Session,
    opportunity: CrmOpportunity,
    action: str,
    before: dict[str, Any],
    after: dict[str, Any],
    actor: str,
    reason: str | None,
    operation_id: uuid.UUID | None,
    changes: dict[str, dict[str, Any]],
) -> CrmChangeLog:
    entry = record_change(
        session,
        OBJECT_TYPE,
        opportunity.id,
        action,
        before or None,
        after or None,
        actor,
        reason,
        operation_id,
    )
    meta = build_field_meta(changes)
    if meta:
        merged = dict(entry.field_meta or {})
        merged.update(meta)
        entry.field_meta = merged
        session.flush()
    return entry


def create_opportunity(
    session: Session,
    data: dict[str, Any],
    *,
    actor: str,
    clock: Clock,
    reason: str | None = None,
    operation_id: uuid.UUID | None = None,
) -> CrmOpportunity:
    """建单：写一条 action=create 的历史，after 为全量跟踪字段快照。"""

    payload = dict(data)
    payload.pop("actor", None)
    orm_updates = validate_payload(payload)
    name = orm_updates.get("name")
    if not name:
        raise ValueError("name 必填")
    stage = orm_updates.get("stage") or "discovery"
    if stage not in STAGES:
        raise ValueError("stage 不合法")

    opportunity = CrmOpportunity(
        id=uuid.uuid4(),
        org_id=session.info["org_id"],
        site_id=session.info["site_id"],
        created_at=clock.now(),
        created_by=actor,
        updated_at=clock.now(),
        stage=stage,
        name=name,
    )
    for field, value in orm_updates.items():
        if field == "stage":
            continue
        setattr(opportunity, field, value)
    session.add(opportunity)
    session.flush()

    current = snapshot(opportunity)
    # 建单只记录有值的字段，None 不进入历史
    after = {k: v for k, v in current.items() if v is not None}
    entry = _write_entry(session, opportunity, "create", {}, after, actor, reason,
                         operation_id, {})
    assert entry is not None
    session.flush()
    return opportunity


def update_opportunity(
    session: Session,
    opportunity: CrmOpportunity,
    payload: dict[str, Any],
    *,
    actor: str,
    clock: Clock,
    reason: str | None = None,
    operation_id: uuid.UUID | None = None,
) -> CrmChangeLog | None:
    """更新跟踪字段；没有变化则不写历史、返回 None。"""

    orm_updates = validate_payload(payload)
    old = snapshot(opportunity)
    new = dict(old)
    for field, value in orm_updates.items():
        spec = FIELD_BY_NAME[field]
        new[field] = to_json_value(spec, value)
    changes = diff(old, new)
    if not changes:
        return None

    before = {name: change["before"] for name, change in changes.items()}
    after = {name: change["after"] for name, change in changes.items()}
    if "stage" in changes:
        action = change_kind(before.get("stage"), after.get("stage"))
    else:
        action = "update"
    _apply(session, opportunity, orm_updates, actor, clock)
    return _write_entry(session, opportunity, action, before, after, actor, reason,
                        operation_id, changes)


def _entry_for_operation(
    session: Session,
    *,
    org_id: uuid.UUID,
    object_id: uuid.UUID,
    operation_id: uuid.UUID,
) -> CrmChangeLog | None:
    from sqlalchemy import select

    return session.execute(
        select(CrmChangeLog).where(
            CrmChangeLog.org_id == org_id,
            CrmChangeLog.operation_id == operation_id,
            CrmChangeLog.object_id == object_id,
            CrmChangeLog.object_type == OBJECT_TYPE,
        )
    ).scalar_one_or_none()


def merge_opportunities(
    session: Session,
    primary: CrmOpportunity,
    merged: CrmOpportunity,
    *,
    actor: str,
    clock: Clock,
    reason: str | None = None,
    operation_id: uuid.UUID | None = None,
) -> tuple[CrmChangeLog, CrmChangeLog]:
    """合并商机：主记录与被合并记录各写一条，共用同一个 operation_id。

    同一 operation_id 重放（HTTP 超时后重试）返回既有两条，不重复写。
    """

    if primary.id == merged.id:
        raise MergeTargetInvalid("不能合并到自己")
    if primary.org_id != merged.org_id:
        raise MergeTargetInvalid("跨组织不能合并")
    if merged.merged_into_id is not None:
        if merged.merged_into_id == primary.id and operation_id is not None:
            existing_primary = _entry_for_operation(
                session, org_id=primary.org_id, object_id=primary.id, operation_id=operation_id
            )
            existing_merged = _entry_for_operation(
                session, org_id=merged.org_id, object_id=merged.id, operation_id=operation_id
            )
            if existing_primary is not None and existing_merged is not None:
                return existing_primary, existing_merged
        raise MergeTargetInvalid(
            "被合并记录已经合并过",
            details={"merged_into_id": str(merged.merged_into_id)},
        )
    if primary.merged_into_id is not None:
        raise MergeTargetInvalid("主记录已被合并，不能再作为主记录")

    op_id = operation_id or uuid.uuid4()
    merged.merged_into_id = primary.id
    merged.updated_at = clock.now()
    primary.updated_at = clock.now()
    session.flush()

    primary_entry = _write_entry(
        session,
        primary,
        "merge_in",
        {},
        {"merged_opportunity_id": str(merged.id)},
        actor,
        reason,
        op_id,
        {},
    )
    merged_entry = _write_entry(
        session,
        merged,
        "merge_into",
        {},
        {"merged_into_id": str(primary.id)},
        actor,
        reason,
        op_id,
        {},
    )
    session.flush()
    return primary_entry, merged_entry


def load_opportunity(
    session: Session,
    opportunity_id: uuid.UUID,
    *,
    org_id: uuid.UUID,
    include_deleted: bool = False,
) -> CrmOpportunity:
    opportunity = session.get(CrmOpportunity, opportunity_id)
    if opportunity is None or opportunity.org_id != org_id:
        raise OpportunityNotFound("商机不存在", details={"opportunity_id": str(opportunity_id)})
    if opportunity.deleted_at is not None and not include_deleted:
        raise OpportunityNotFound("商机已删除", details={"opportunity_id": str(opportunity_id)})
    return opportunity
