"""crm_change_log 与 record_change 的契约：签名、幂等、租户、时间递增。"""

from __future__ import annotations

import inspect
import uuid

import pytest
from sqlalchemy import select

from app.change_log import OBJECT_TYPE, record_change
from app.db import to_iso
from app.models import CrmChangeLog
from tests.helpers import TENANT_ORG, entries_for, make_opportunity, update_fields


def test_signature_matches_the_shared_contract():
    signature = inspect.signature(record_change)
    assert list(signature.parameters) == [
        "session",
        "object_type",
        "object_id",
        "action",
        "before",
        "after",
        "actor",
        "reason",
        "operation_id",
    ]
    assert signature.parameters["reason"].default is None
    assert signature.parameters["operation_id"].default is None


def test_entry_persists_before_after_actor_and_reason(session, clock):
    object_id = uuid.uuid4()
    entry = record_change(
        session,
        OBJECT_TYPE,
        object_id,
        "update",
        {"seats_needed": 10},
        {"seats_needed": 12},
        "alice",
        reason="客户加位",
    )
    assert entry.id is not None
    assert entry.before == {"seats_needed": 10}
    assert entry.after == {"seats_needed": 12}
    assert entry.actor == "alice"
    assert entry.reason == "客户加位"
    assert entry.field_meta == {}
    assert entry.object_type == OBJECT_TYPE
    assert entry.object_id == object_id


def test_tenant_comes_from_session_info(session, clock):
    entry = record_change(session, OBJECT_TYPE, uuid.uuid4(), "update", {}, {"name": "x"}, "a")
    assert entry.org_id == TENANT_ORG
    assert entry.site_id == session.info["site_id"]


def test_record_change_does_not_commit(session, clock):
    object_id = uuid.uuid4()
    record_change(session, OBJECT_TYPE, object_id, "update", {}, {"name": "x"}, "a")
    session.rollback()
    remaining = session.execute(
        select(CrmChangeLog).where(CrmChangeLog.object_id == object_id)
    ).scalars().all()
    assert remaining == []


def test_same_operation_is_idempotent_for_one_object(session, clock):
    object_id = uuid.uuid4()
    op = uuid.uuid4()
    first = record_change(
        session, OBJECT_TYPE, object_id, "merge_in", {}, {"a": 1}, "eve", operation_id=op
    )
    second = record_change(
        session, OBJECT_TYPE, object_id, "merge_in", {}, {"a": 1}, "eve", operation_id=op
    )
    assert first.id == second.id
    rows = session.execute(
        select(CrmChangeLog).where(CrmChangeLog.operation_id == op)
    ).scalars().all()
    assert len(rows) == 1


def test_same_operation_can_span_two_objects(session, clock):
    op = uuid.uuid4()
    record_change(session, OBJECT_TYPE, uuid.uuid4(), "merge_in", {}, {"a": 1}, "eve",
                  operation_id=op)
    record_change(session, OBJECT_TYPE, uuid.uuid4(), "merge_into", {}, {"b": 1}, "eve",
                  operation_id=op)
    rows = session.execute(
        select(CrmChangeLog).where(CrmChangeLog.operation_id == op)
    ).scalars().all()
    assert len(rows) == 2


def test_timestamps_are_strictly_increasing_under_frozen_clock(session, clock):
    opportunity = make_opportunity(session, clock)
    for index in range(5):
        update_fields(session, clock, opportunity, seats_needed=index + 20)
    entries = entries_for(session, opportunity.id)
    stamps = [entry.created_at for entry in entries]
    assert stamps == sorted(stamps)
    assert len(set(stamps)) == len(stamps) == 6


def test_frozen_clock_timestamp_is_written_verbatim(session, clock):
    opportunity = make_opportunity(session, clock)
    entry = entries_for(session, opportunity.id)[0]
    assert to_iso(entry.created_at) == to_iso(clock.now())


def test_bigint_amount_roundtrip_beyond_double_precision(session, clock):
    big = 9_007_199_254_740_993  # 2^53 + 1，浮点会失真
    opportunity = make_opportunity(session, clock, expected_first_year_amount_fen=big)
    entry = entries_for(session, opportunity.id)[0]
    assert entry.after["expected_first_year_amount_fen"] == big
    assert opportunity.expected_first_year_amount_fen == big


def test_soft_deleted_entries_are_ignored_by_history(session, clock):
    from app.history_view import list_history

    opportunity = make_opportunity(session, clock)
    update_fields(session, clock, opportunity, seats_needed=99)
    entries = entries_for(session, opportunity.id)
    entries[0].deleted_at = clock.now()
    session.flush()

    page = list_history(session, org_id=TENANT_ORG, object_id=opportunity.id, limit=20)
    assert [item["action"] for item in page["items"]] == ["update"]


def test_history_is_scoped_to_object_and_type(session, clock):
    from app.history_view import list_history

    first = make_opportunity(session, clock)
    second = make_opportunity(session, clock, name="另一个商机")
    page = list_history(session, org_id=TENANT_ORG, object_id=first.id, limit=20)
    assert {item["id"] for item in page["items"]}.isdisjoint(
        {entry.id for entry in entries_for(session, second.id)}
    )


def test_cross_object_pagination_does_not_leak(session, clock):
    from app.history_view import list_history

    first = make_opportunity(session, clock)
    second = make_opportunity(session, clock, name="另一个商机")
    update_fields(session, clock, second, seats_needed=3)
    page = list_history(session, org_id=TENANT_ORG, object_id=first.id, limit=100)
    assert len(page["items"]) == 1
    assert page["items"][0]["action"] == "create"


def test_reason_and_operation_id_are_optional(session, clock):
    entry = record_change(session, OBJECT_TYPE, uuid.uuid4(), "update", {}, {"x": 1}, "a")
    assert entry.reason is None
    assert entry.operation_id is None
