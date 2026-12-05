"""接口出入参模型（pydantic v2）。"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class OpportunityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    site_id: uuid.UUID
    name: str
    owner_user_id: uuid.UUID | None = None
    stage: str
    win_probability: Decimal | None = None
    expected_first_year_amount_fen: int | None = None
    membership_tier: str | None = None
    space_type: str | None = None
    seats_needed: int | None = None
    area_sqm: Decimal | None = None
    expected_move_in_date: date | None = None
    expected_close_date: date | None = None
    lost_reason: str | None = None
    closed_at: datetime | None = None
    force_reason: str | None = None
    merged_into_id: uuid.UUID | None = None
    created_at: datetime
    created_by: str
    updated_at: datetime


class StageHistoryItem(BaseModel):
    stage: str
    entered_at: str
    left_at: str | None
    days_in_stage: int
    changed_by: str | None
    note: str | None


class HistoryItem(BaseModel):
    id: str
    action: str
    actor: str
    reason: str | None = None
    operation_id: str | None = None
    created_at: str
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    # 逐字段变化：{字段: {before, after}}；金额字段额外带 significant / delta_fen
    changes: dict[str, dict[str, Any]] = Field(default_factory=dict)


class HistoryPage(BaseModel):
    items: list[HistoryItem]
    limit: int
    has_more: bool
    next_cursor: str | None = None


class OpportunityUpdateOut(BaseModel):
    opportunity: OpportunityOut
    change_id: uuid.UUID | None = None
    action: str | None = None


class MergeRequest(BaseModel):
    merged_opportunity_id: uuid.UUID
    reason: str | None = None
    operation_id: uuid.UUID | None = None


class MergeOut(BaseModel):
    primary: OpportunityOut
    merged: OpportunityOut
    operation_id: uuid.UUID
    primary_change_id: uuid.UUID
    merged_change_id: uuid.UUID


class UpdateRequest(BaseModel):
    """PATCH 体：字典形态传递，字段校验在 tracked_fields 注册表里做。"""

    model_config = ConfigDict(extra="allow")

    reason: str | None = None
