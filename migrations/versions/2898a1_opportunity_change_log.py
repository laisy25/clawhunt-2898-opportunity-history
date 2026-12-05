"""2898 商机变更历史：crm_opportunity + crm_change_log

Revision ID: 2898a1
Revises:
Create Date: 2026-03-01 09:00:00

说明：
- crm_change_log 按「企业变更历史」工单的通用表落地，字段与 record_change 签名一致；
  该工单合入时用上游迁移替换本文件里 crm_change_log 的建表段，业务代码不动。
- 历史查询的键集分页索引建成 (created_at DESC, id DESC)，深翻不走排序。
- 同一 operation_id 对同一对象唯一（部分唯一索引），合并重试不会写重复历史。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "2898a1"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "crm_opportunity",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("stage", sa.String(length=32), nullable=False,
                  server_default=sa.text("'discovery'")),
        sa.Column("win_probability", sa.Numeric(5, 2), nullable=True),
        sa.Column("expected_first_year_amount_fen", sa.BigInteger(), nullable=True),
        sa.Column("membership_tier", sa.String(length=64), nullable=True),
        sa.Column("space_type", sa.String(length=64), nullable=True),
        sa.Column("seats_needed", sa.Integer(), nullable=True),
        sa.Column("area_sqm", sa.Numeric(12, 2), nullable=True),
        sa.Column("expected_move_in_date", sa.Date(), nullable=True),
        sa.Column("expected_close_date", sa.Date(), nullable=True),
        sa.Column("lost_reason", sa.Text(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("force_reason", sa.Text(), nullable=True),
        sa.Column("merged_into_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("crm_opportunity.id"), nullable=True),
        sa.CheckConstraint(
            "stage IN ('discovery','proposal','negotiation','won','lost')",
            name="ck_crm_opportunity_stage",
        ),
        sa.CheckConstraint(
            "expected_first_year_amount_fen IS NULL OR expected_first_year_amount_fen >= 0",
            name="ck_crm_opportunity_amount_non_negative",
        ),
        sa.CheckConstraint(
            "win_probability IS NULL OR (win_probability >= 0 AND win_probability <= 100)",
            name="ck_crm_opportunity_win_probability",
        ),
        sa.CheckConstraint(
            "seats_needed IS NULL OR seats_needed >= 0",
            name="ck_crm_opportunity_seats_non_negative",
        ),
        sa.CheckConstraint(
            "merged_into_id IS NULL OR merged_into_id <> id",
            name="ck_crm_opportunity_merge_not_self",
        ),
    )
    op.create_index("ix_crm_opportunity_org_stage", "crm_opportunity", ["org_id", "stage"])
    op.create_index("ix_crm_opportunity_org_created", "crm_opportunity", ["org_id", "created_at"])

    op.create_table(
        "crm_change_log",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("object_type", sa.String(length=64), nullable=False),
        sa.Column("object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("before", postgresql.JSONB(), nullable=True),
        sa.Column("after", postgresql.JSONB(), nullable=True),
        sa.Column("field_meta", postgresql.JSONB(), nullable=False,
                  server_default=sa.text("'{}'::jsonb")),
        sa.Column("actor", sa.String(length=128), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("operation_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.execute(
        "CREATE INDEX ix_crm_change_log_object_time ON crm_change_log "
        "(org_id, object_type, object_id, created_at DESC, id DESC)"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_crm_change_log_operation ON crm_change_log "
        "(org_id, operation_id, object_id) WHERE operation_id IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_index("uq_crm_change_log_operation", table_name="crm_change_log")
    op.drop_index("ix_crm_change_log_object_time", table_name="crm_change_log")
    op.drop_table("crm_change_log")
    op.drop_index("ix_crm_opportunity_org_created", table_name="crm_opportunity")
    op.drop_index("ix_crm_opportunity_org_stage", table_name="crm_opportunity")
    op.drop_table("crm_opportunity")
