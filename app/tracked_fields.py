"""商机跟踪字段注册表 + 金额变化显著性判定。

注册的 14 个字段就是进入变更历史的全部字段；不在表里的字段即使改了也不留痕
（例如派生字段、统计字段），避免历史被噪声灌满。

金额显著性（整数运算，不引入浮点）：|新值 − 旧值| × 5 ≥ 旧值 即视为 ≥20% 变化。
- 旧值缺失（None）：没有比较基准，significant=false，delta 记 null；
- 旧值为 0：任何非零变化都算显著，delta 记变化量；
- 新值被清空（None）：同样没有比较基准，significant=false。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from app.errors import InvalidFieldValue, UnknownField
from app.models import STAGES

AMOUNT_FIELD = "expected_first_year_amount_fen"


@dataclass(frozen=True)
class FieldSpec:
    name: str
    kind: str  # text | stage | uuid | int | bigint | decimal | date | timestamptz
    label: str


TRACKED_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("name", "text", "商机名称"),
    FieldSpec("owner_user_id", "uuid", "负责人"),
    FieldSpec("stage", "stage", "阶段"),
    FieldSpec("win_probability", "decimal", "赢单概率(%)"),
    FieldSpec(AMOUNT_FIELD, "bigint", "预计首年金额(分)"),
    FieldSpec("membership_tier", "text", "会员档位"),
    FieldSpec("space_type", "text", "空间类型"),
    FieldSpec("seats_needed", "int", "工位需求"),
    FieldSpec("area_sqm", "decimal", "面积(平米)"),
    FieldSpec("expected_move_in_date", "date", "预计入驻日期"),
    FieldSpec("expected_close_date", "date", "预计签约日期"),
    FieldSpec("lost_reason", "text", "输单原因"),
    FieldSpec("closed_at", "timestamptz", "关闭时间"),
    FieldSpec("force_reason", "text", "强制推进原因"),
)

TRACKED_FIELD_NAMES: tuple[str, ...] = tuple(spec.name for spec in TRACKED_FIELDS)
FIELD_BY_NAME: dict[str, FieldSpec] = {spec.name: spec for spec in TRACKED_FIELDS}

_DECIMALS = {"win_probability": Decimal("0.01"), "area_sqm": Decimal("0.01")}


# ---------------------------------------------------------------- 取值与校验


def to_json_value(spec: FieldSpec, value: Any) -> Any:
    """把 ORM 值转成 JSONB 可存、可比对的形式（时间统一 UTC ISO）。"""

    if value is None:
        return None
    if spec.kind == "uuid":
        return str(value)
    if spec.kind == "bigint" or spec.kind == "int":
        return int(value)
    if spec.kind == "decimal":
        return float(Decimal(value))
    if spec.kind == "date":
        return value.isoformat() if isinstance(value, date) else str(value)
    if spec.kind == "timestamptz":
        if isinstance(value, datetime):
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        return str(value)
    return value


def parse_value(spec: FieldSpec, raw: Any) -> Any:
    """把请求里的原始值校验并转成数据库列类型；不合法抛 422。"""

    if raw is None:
        return None
    try:
        if spec.kind in {"text"}:
            if not isinstance(raw, str):
                raise TypeError("需要字符串")
            text = raw.strip()
            return text or None
        if spec.kind == "stage":
            if not isinstance(raw, str) or raw.strip() not in STAGES:
                raise ValueError(f"阶段必须是 {'/'.join(STAGES)} 之一")
            return raw.strip()
        if spec.kind == "uuid":
            return uuid.UUID(str(raw))
        if spec.kind == "int" or spec.kind == "bigint":
            if isinstance(raw, bool):
                raise TypeError("不接受布尔值")
            if isinstance(raw, float) and not raw.is_integer():
                raise TypeError("需要整数")
            value = int(raw)
            if value < 0:
                raise ValueError("不能为负数")
            return value
        if spec.kind == "decimal":
            if isinstance(raw, bool):
                raise TypeError("不接受布尔值")
            value = Decimal(str(raw))
            if not value.is_finite():
                raise ValueError("需要有限数值")
            quantum = _DECIMALS[spec.name]
            value = value.quantize(quantum)
            if value < 0:
                raise ValueError("不能为负数")
            if spec.name == "win_probability" and value > 100:
                raise ValueError("赢单概率不能超过 100")
            return value
        if spec.kind == "date":
            if isinstance(raw, datetime):
                return raw.date()
            if isinstance(raw, date):
                return raw
            return date.fromisoformat(str(raw)[:10])
        if spec.kind == "timestamptz":
            if isinstance(raw, datetime):
                value = raw
            else:
                value = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            return value.astimezone(timezone.utc)
    except (TypeError, ValueError, InvalidOperation) as exc:
        raise InvalidFieldValue(f"字段 {spec.name} 不合法：{exc}",
                                details={"field": spec.name}) from exc
    raise InvalidFieldValue(f"字段 {spec.name} 类型未实现", details={"field": spec.name})


def validate_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """校验 PATCH 请求体：未知字段 422；只接受注册表里的字段。"""

    unknown = sorted(set(payload) - set(FIELD_BY_NAME))
    if unknown:
        raise UnknownField("存在未注册的字段", details={"fields": unknown})
    return {name: parse_value(FIELD_BY_NAME[name], raw) for name, raw in payload.items()}


# ---------------------------------------------------------------- 快照与差异


def snapshot(opportunity: Any) -> dict[str, Any]:
    """取商机当前跟踪字段快照（含 None），作为差异计算的基准。"""

    return {
        spec.name: to_json_value(spec, getattr(opportunity, spec.name, None))
        for spec in TRACKED_FIELDS
    }


def diff(old: dict[str, Any], new: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """按注册表顺序算差异；只返回真正变化的字段。"""

    changes: dict[str, dict[str, Any]] = {}
    for spec in TRACKED_FIELDS:
        before = old.get(spec.name)
        after = new.get(spec.name)
        if before != after:
            changes[spec.name] = {"before": before, "after": after}
    return changes


def amount_significance(before: Any, after: Any) -> dict[str, Any]:
    """金额变化显著性：|Δ| × 5 ≥ 旧值（整数运算）。"""

    old = None if before is None else int(before)
    new = None if after is None else int(after)
    if old is None or new is None:
        return {"significant": False, "delta_fen": None, "old_fen": old, "new_fen": new}
    delta = new - old
    if old == 0:
        significant = new != 0
    else:
        significant = abs(delta) * 5 >= old
    return {"significant": significant, "delta_fen": delta, "old_fen": old, "new_fen": new}


def build_field_meta(changes: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """把逐字段附加信息写入历史（本单只对金额字段附 significant）。"""

    meta: dict[str, Any] = {}
    amount = changes.get(AMOUNT_FIELD)
    if amount is not None:
        meta[AMOUNT_FIELD] = amount_significance(amount["before"], amount["after"])
    return meta


def is_significant(before: Any, after: Any) -> bool:
    return bool(amount_significance(before, after)["significant"])
