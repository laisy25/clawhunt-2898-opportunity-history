"""变更历史查询：游标（keyset）分页，不用 OFFSET。

游标是 (created_at, id) 的不透明编码；翻页条件 `(created_at, id) < (游标)`，
配合 (org_id, object_type, object_id, created_at DESC, id DESC) 索引，深翻不退化。
limit 默认 20、最大 100；非法游标 400。
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from app.change_log import OBJECT_TYPE
from app.db import as_utc, to_iso
from app.errors import InvalidCursor
from app.models import CrmChangeLog
from app.tracked_fields import AMOUNT_FIELD, amount_significance


def encode_cursor(entry: CrmChangeLog) -> str:
    raw = json.dumps(
        {"t": to_iso(as_utc(entry.created_at)), "i": str(entry.id)},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(raw: str) -> tuple[datetime, uuid.UUID]:
    try:
        padded = raw + "=" * (-len(raw) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        created_at = datetime.fromisoformat(str(payload["t"]).replace("Z", "+00:00"))
        entry_id = uuid.UUID(str(payload["i"]))
    except (ValueError, KeyError, TypeError, binascii.Error) as exc:
        raise InvalidCursor("游标不合法", details={"cursor": str(raw)[:64]}) from exc
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    return as_utc(created_at), entry_id


def _serialize(entry: CrmChangeLog) -> dict[str, Any]:
    before = entry.before or {}
    after = entry.after or {}
    meta = entry.field_meta or {}
    changes: dict[str, Any] = {}
    for field in sorted(set(before) | set(after)):
        item: dict[str, Any] = {"before": before.get(field), "after": after.get(field)}
        if field == AMOUNT_FIELD:
            # 写入时已判定；老数据/上游未写 meta 时按同一整数规则现算，口径不变
            info = meta.get(field) or amount_significance(before.get(field), after.get(field))
            item["significant"] = bool(info.get("significant"))
            item["delta_fen"] = info.get("delta_fen")
        changes[field] = item
    return {
        "id": str(entry.id),
        "action": entry.action,
        "actor": entry.actor,
        "reason": entry.reason,
        "operation_id": str(entry.operation_id) if entry.operation_id else None,
        "created_at": to_iso(as_utc(entry.created_at)),
        "before": before or None,
        "after": after or None,
        "changes": changes,
    }


def list_history(
    session: Session,
    *,
    org_id: uuid.UUID,
    object_id: uuid.UUID,
    limit: int,
    cursor: str | None = None,
    object_type: str = OBJECT_TYPE,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), 100))
    stmt = (
        select(CrmChangeLog)
        .where(
            CrmChangeLog.org_id == org_id,
            CrmChangeLog.object_type == object_type,
            CrmChangeLog.object_id == object_id,
            CrmChangeLog.deleted_at.is_(None),
        )
        .order_by(CrmChangeLog.created_at.desc(), CrmChangeLog.id.desc())
        .limit(limit + 1)
    )
    if cursor:
        created_at, entry_id = decode_cursor(cursor)
        stmt = stmt.where(
            tuple_(CrmChangeLog.created_at, CrmChangeLog.id) < tuple_(created_at, entry_id)
        )
    rows = list(session.execute(stmt).scalars())
    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor = encode_cursor(page[-1]) if has_more and page else None
    return {
        "items": [_serialize(entry) for entry in page],
        "limit": limit,
        "has_more": has_more,
        "next_cursor": next_cursor,
    }
