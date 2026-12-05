"""HTTP 路由：本单的两个查询接口 + 一个写入口（验证用，可关）。

约定：
- 权限码 crm.opportunity.read 保护两个查询接口；写入口用 crm.opportunity.write；
- 租户来自 X-Org-Id / X-Site-Id / X-Actor，缺省取环境默认值；
- 阶段历程返回数组（与工单约定一致），「现在」的时间写在响应头 X-As-Of。
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import (
    get_actor,
    get_clock,
    get_org_id,
    get_page_limit,
    get_session,
    get_site_id,
    require_permission,
)
from app.api.schemas import (
    HistoryPage,
    MergeOut,
    MergeRequest,
    OpportunityOut,
    OpportunityUpdateOut,
    StageHistoryItem,
)
from app.db import Clock, to_iso
from app.history_view import list_history
from app.iam import READ_PERMISSION, WRITE_PERMISSION
from app.opportunity_service import (
    create_opportunity,
    load_opportunity,
    merge_opportunities,
    update_opportunity,
)
from app.stage_history import get_stage_history

router = APIRouter(prefix="/api/crm", tags=["crm"])
demo_router = APIRouter(prefix="/api/crm", tags=["crm-demo"])

READ = Depends(require_permission(READ_PERMISSION))
WRITE = Depends(require_permission(WRITE_PERMISSION))


@router.get(
    "/opportunities/{opportunity_id}/stage-history",
    response_model=list[StageHistoryItem],
    dependencies=[READ],
    summary="商机阶段历程（从 crm_change_log 推导）",
)
def get_stage_history_endpoint(
    opportunity_id: uuid.UUID,
    response: Response,
    session: Session = Depends(get_session),
    org_id: uuid.UUID = Depends(get_org_id),
    clock: Clock = Depends(get_clock),
) -> list[dict[str, Any]]:
    opportunity = load_opportunity(session, opportunity_id, org_id=org_id)
    items, as_of = get_stage_history(session, org_id=org_id, opportunity=opportunity, clock=clock)
    response.headers["X-As-Of"] = to_iso(as_of) or ""
    return items


@router.get(
    "/opportunities/{opportunity_id}/history",
    response_model=HistoryPage,
    dependencies=[READ],
    summary="商机变更历史（游标分页，默认 20 / 最大 100）",
)
def get_history_endpoint(
    opportunity_id: uuid.UUID,
    session: Session = Depends(get_session),
    org_id: uuid.UUID = Depends(get_org_id),
    limit: int = Depends(get_page_limit),
    cursor: str | None = Query(default=None, description="上一页返回的 next_cursor"),
) -> dict[str, Any]:
    opportunity = load_opportunity(session, opportunity_id, org_id=org_id)
    return list_history(session, org_id=org_id, object_id=opportunity.id, limit=limit, cursor=cursor)


@demo_router.post(
    "/opportunities",
    response_model=OpportunityOut,
    status_code=201,
    dependencies=[WRITE],
    summary="建单（验证与联调用，可凭 CRM_DEMO_ENDPOINTS=0 关闭）",
)
def create_opportunity_endpoint(
    payload: dict[str, Any],
    session: Session = Depends(get_session),
    actor: str = Depends(get_actor),
    clock: Clock = Depends(get_clock),
) -> Any:
    reason = payload.get("reason") if isinstance(payload.get("reason"), str) else None
    data = {key: value for key, value in payload.items() if key != "reason"}
    return create_opportunity(session, data, actor=actor, clock=clock, reason=reason)


@demo_router.patch(
    "/opportunities/{opportunity_id}",
    response_model=OpportunityUpdateOut,
    dependencies=[WRITE],
    summary="更新跟踪字段（每次写入留痕）",
)
def update_opportunity_endpoint(
    opportunity_id: uuid.UUID,
    payload: dict[str, Any],
    session: Session = Depends(get_session),
    org_id: uuid.UUID = Depends(get_org_id),
    actor: str = Depends(get_actor),
    clock: Clock = Depends(get_clock),
) -> dict[str, Any]:
    opportunity = load_opportunity(session, opportunity_id, org_id=org_id)
    reason = payload.pop("reason", None)
    operation_id = payload.pop("operation_id", None)
    entry = update_opportunity(
        session,
        opportunity,
        payload,
        actor=actor,
        clock=clock,
        reason=reason if isinstance(reason, str) else None,
        operation_id=uuid.UUID(str(operation_id)) if operation_id else None,
    )
    return {
        "opportunity": opportunity,
        "change_id": entry.id if entry else None,
        "action": entry.action if entry else None,
    }


@demo_router.post(
    "/opportunities/{opportunity_id}/merge",
    response_model=MergeOut,
    dependencies=[WRITE],
    summary="合并商机（主记录与被合并记录各写一条，共用 operation_id）",
)
def merge_opportunity_endpoint(
    opportunity_id: uuid.UUID,
    payload: MergeRequest,
    session: Session = Depends(get_session),
    org_id: uuid.UUID = Depends(get_org_id),
    actor: str = Depends(get_actor),
    clock: Clock = Depends(get_clock),
) -> dict[str, Any]:
    primary = load_opportunity(session, opportunity_id, org_id=org_id)
    merged = load_opportunity(session, payload.merged_opportunity_id, org_id=org_id)
    primary_entry, merged_entry = merge_opportunities(
        session,
        primary,
        merged,
        actor=actor,
        clock=clock,
        reason=payload.reason,
        operation_id=payload.operation_id,
    )
    return {
        "primary": primary,
        "merged": merged,
        "operation_id": primary_entry.operation_id,
        "primary_change_id": primary_entry.id,
        "merged_change_id": merged_entry.id,
    }
