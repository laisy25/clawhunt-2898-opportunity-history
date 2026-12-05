"""测试辅助：冻结时钟、造数与推进阶段的便捷函数。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.db import Clock
from app.models import CrmChangeLog, CrmOpportunity
from app.opportunity_service import create_opportunity, update_opportunity

T0 = datetime(2026, 3, 1, 9, 0, 0, tzinfo=timezone.utc)
TENANT_ORG = uuid.UUID("11111111-1111-1111-1111-111111111111")
TENANT_SITE = uuid.UUID("22222222-2222-2222-2222-222222222222")
OTHER_ORG = uuid.UUID("33333333-3333-3333-3333-333333333333")

BASE_OPPORTUNITY: dict[str, Any] = {
    "name": "星海科技 2026 年度会员空间",
    "stage": "discovery",
    "win_probability": 20,
    "expected_first_year_amount_fen": 100_000,
    "membership_tier": "gold",
    "space_type": "independent_office",
    "seats_needed": 12,
    "area_sqm": 180.5,
    "expected_move_in_date": "2026-06-01",
    "expected_close_date": "2026-05-15",
}


class FrozenClock:
    """可控时钟：now() 立刻返回设定值，测试里显式 advance。"""

    def __init__(self, at: datetime) -> None:
        self._at = at

    def now(self) -> datetime:
        return self._at

    def advance(self, *, days: float = 0, hours: float = 0, seconds: float = 0,
                microseconds: float = 0) -> datetime:
        self._at = self._at + timedelta(
            days=days, hours=hours, seconds=seconds, microseconds=microseconds
        )
        return self._at

    def set(self, at: datetime) -> datetime:
        self._at = at
        return self._at


def make_opportunity(
    session: Session,
    clock: Clock,
    *,
    actor: str = "alice",
    reason: str | None = None,
    **overrides: Any,
) -> CrmOpportunity:
    data = dict(BASE_OPPORTUNITY)
    data.update(overrides)
    return create_opportunity(session, data, actor=actor, clock=clock, reason=reason)


def change_stage(
    session: Session,
    clock: Clock,
    opportunity: CrmOpportunity,
    stage: str,
    *,
    actor: str = "bob",
    reason: str | None = None,
    advance_days: float | None = None,
    **extra: Any,
) -> CrmChangeLog | None:
    if advance_days:
        clock.advance(days=advance_days)
    payload: dict[str, Any] = {"stage": stage}
    payload.update(extra)
    return update_opportunity(
        session, opportunity, payload, actor=actor, clock=clock, reason=reason
    )


def update_fields(
    session: Session,
    clock: Clock,
    opportunity: CrmOpportunity,
    *,
    actor: str = "bob",
    reason: str | None = None,
    **fields: Any,
) -> CrmChangeLog | None:
    return update_opportunity(
        session, opportunity, dict(fields), actor=actor, clock=clock, reason=reason
    )


def walk_five_stage_sequence(
    session: Session,
    clock: Clock,
    opportunity: CrmOpportunity,
) -> None:
    """discovery → proposal → negotiation → proposal → won（含一次回退）。"""

    change_stage(session, clock, opportunity, "proposal", actor="bob",
                 reason="需求确认，进入方案", advance_days=2)
    change_stage(session, clock, opportunity, "negotiation", actor="carol",
                 reason="方案通过，进入商务谈判", advance_days=3)
    change_stage(session, clock, opportunity, "proposal", actor="bob",
                 reason="客户要求补充会员权益，退回方案", advance_days=4)
    change_stage(session, clock, opportunity, "won", actor="dave",
                 reason="签约并付款", advance_days=5)


def entries_for(session: Session, object_id: uuid.UUID) -> list[CrmChangeLog]:
    from sqlalchemy import select

    stmt = (
        select(CrmChangeLog)
        .where(CrmChangeLog.object_id == object_id)
        .order_by(CrmChangeLog.created_at.asc(), CrmChangeLog.id.asc())
    )
    return list(session.execute(stmt).scalars())


def iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
