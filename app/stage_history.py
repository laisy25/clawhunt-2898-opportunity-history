"""阶段历程推导：只读 crm_change_log，不引入第二张「阶段快照表」。

规则：
- 建单那条（action=create 且 after 含 stage）是第 1 段的起点；
- 之后每条 after.stage 与上一段不同的历史，开启一段新历程；
- 后退（negotiation → proposal）、重开（lost/won → proposal）都按实际发生顺序各成一段；
- 当前阶段 left_at=null，days_in_stage 用注入时钟算到「现在」；
- days_in_stage = 完整 24 小时数（floor(秒差 / 86400)，UTC），不做日历日四舍五入。

没有建单历史时（历史功能上线前的老数据）退回商机自身 created_at / created_by 作第 1 段，
保证接口对存量数据也能给出一条有意义的历程。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.change_log import OBJECT_TYPE
from app.db import Clock, as_utc, to_iso
from app.models import CrmChangeLog, CrmOpportunity


def _days_between(start: datetime, end: datetime) -> int:
    seconds = (as_utc(end) - as_utc(start)).total_seconds()
    return max(0, int(seconds // 86400))


def load_entries(
    session: Session,
    *,
    org_id: uuid.UUID,
    object_id: uuid.UUID,
    object_type: str = OBJECT_TYPE,
) -> list[CrmChangeLog]:
    stmt = (
        select(CrmChangeLog)
        .where(
            CrmChangeLog.org_id == org_id,
            CrmChangeLog.object_type == object_type,
            CrmChangeLog.object_id == object_id,
            CrmChangeLog.deleted_at.is_(None),
        )
        .order_by(CrmChangeLog.created_at.asc(), CrmChangeLog.id.asc())
    )
    return list(session.execute(stmt).scalars())


def build_stage_history(
    entries: Iterable[CrmChangeLog],
    opportunity: CrmOpportunity,
    now: datetime,
) -> list[dict[str, Any]]:
    """纯函数：给定历史（已按时间升序）与商机，产出阶段历程。"""

    segments: list[dict[str, Any]] = []
    for entry in entries:
        after = entry.after or {}
        before = entry.before or {}
        if "stage" not in after:
            continue
        new_stage = after["stage"]

        if not segments:
            if entry.action == "create" or before.get("stage") is None:
                segments.append(
                    {
                        "stage": new_stage,
                        "entered_at": as_utc(entry.created_at),
                        "changed_by": entry.actor,
                        "note": entry.reason,
                    }
                )
            else:
                # 无建单历史：用商机自身创建时间补齐第 1 段，再吃这条转换
                segments.append(
                    {
                        "stage": before.get("stage"),
                        "entered_at": as_utc(opportunity.created_at),
                        "changed_by": opportunity.created_by,
                        "note": None,
                    }
                )
            if segments and new_stage == segments[-1]["stage"]:
                continue

        if new_stage != segments[-1]["stage"]:
            segments.append(
                {
                    "stage": new_stage,
                    "entered_at": as_utc(entry.created_at),
                    "changed_by": entry.actor,
                    "note": entry.reason,
                }
            )

    if not segments:
        # 一条带阶段的历史都没有：按商机当前状态给一段，接口不返回空数组
        segments.append(
            {
                "stage": opportunity.stage,
                "entered_at": as_utc(opportunity.created_at),
                "changed_by": opportunity.created_by,
                "note": None,
            }
        )

    now = as_utc(now)
    items: list[dict[str, Any]] = []
    for index, segment in enumerate(segments):
        left_at = segments[index + 1]["entered_at"] if index + 1 < len(segments) else None
        end = left_at if left_at is not None else now
        items.append(
            {
                "stage": segment["stage"],
                "entered_at": to_iso(segment["entered_at"]),
                "left_at": to_iso(left_at),
                "days_in_stage": _days_between(segment["entered_at"], end),
                "changed_by": segment["changed_by"],
                "note": segment["note"],
            }
        )
    return items


def get_stage_history(
    session: Session,
    *,
    org_id: uuid.UUID,
    opportunity: CrmOpportunity,
    clock: Clock,
) -> tuple[list[dict[str, Any]], datetime]:
    entries = load_entries(session, org_id=org_id, object_id=opportunity.id)
    now = as_utc(clock.now())
    return build_stage_history(entries, opportunity, now), now
