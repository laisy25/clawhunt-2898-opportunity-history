"""ORM：商机主表 + 通用变更历史表（crm_change_log 与 record_change 的落地实现）。

统一审计列：id(UUID)、org_id、site_id、created_at、created_by、updated_at、deleted_at。
金额一律以「分」存 BIGINT 整数。
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, new_id, utcnow

STAGES = ("discovery", "proposal", "negotiation", "won", "lost")


class CrmOpportunity(Base):
    __tablename__ = "crm_opportunity"

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=new_id)
    org_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    created_by: Mapped[str] = mapped_column(String(128), nullable=False, default="system")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True), nullable=True)
    stage: Mapped[str] = mapped_column(String(32), nullable=False, default="discovery")
    win_probability: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    expected_first_year_amount_fen: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    membership_tier: Mapped[str | None] = mapped_column(String(64), nullable=True)
    space_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    seats_needed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    area_sqm: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    expected_move_in_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    expected_close_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    lost_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    force_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 合并：被合并记录指向主记录（保留行，不做物理删除，便于回溯）
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("crm_opportunity.id"), nullable=True
    )

    __table_args__ = (
        CheckConstraint("stage IN ('discovery','proposal','negotiation','won','lost')",
                        name="ck_crm_opportunity_stage"),
        CheckConstraint(
            "expected_first_year_amount_fen IS NULL OR expected_first_year_amount_fen >= 0",
            name="ck_crm_opportunity_amount_non_negative",
        ),
        CheckConstraint(
            "win_probability IS NULL OR (win_probability >= 0 AND win_probability <= 100)",
            name="ck_crm_opportunity_win_probability",
        ),
        CheckConstraint(
            "seats_needed IS NULL OR seats_needed >= 0",
            name="ck_crm_opportunity_seats_non_negative",
        ),
        CheckConstraint("merged_into_id IS NULL OR merged_into_id <> id",
                        name="ck_crm_opportunity_merge_not_self"),
        Index("ix_crm_opportunity_org_stage", "org_id", "stage"),
        Index("ix_crm_opportunity_org_created", "org_id", "created_at"),
    )


class CrmChangeLog(Base):
    __tablename__ = "crm_change_log"

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=new_id)
    org_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    created_by: Mapped[str] = mapped_column(String(128), nullable=False, default="system")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    object_type: Mapped[str] = mapped_column(String(64), nullable=False)
    object_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    before: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    after: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # 逐字段附加信息，本单用于「金额变化 ≥20% → significant=true」
    field_meta: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict,
                                             server_default=text("'{}'::jsonb"))
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    operation_id: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True), nullable=True)

    __table_args__ = (
        # 键集分页走 (org_id, object_type, object_id, created_at, id)；
        # 生产库里由迁移建成 created_at DESC, id DESC（见 migrations/versions）
        Index(
            "ix_crm_change_log_object_time",
            "org_id",
            "object_type",
            "object_id",
            "created_at",
            "id",
        ),
        # 同一 operation_id 对同一对象只允许一条：合并重试不会写出第二条
        Index(
            "uq_crm_change_log_operation",
            "org_id",
            "operation_id",
            "object_id",
            unique=True,
            postgresql_where=text("operation_id IS NOT NULL"),
        ),
    )
