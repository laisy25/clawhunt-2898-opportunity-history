"""阶段历程：从 crm_change_log 推导，按实际发生顺序（含后退与重开）。"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from app.db import as_utc, to_iso
from app.errors import OpportunityNotFound
from app.models import CrmChangeLog
from app.opportunity_service import load_opportunity, merge_opportunities
from app.stage_history import get_stage_history
from tests.helpers import (
    OTHER_ORG,
    TENANT_ORG,
    change_stage,
    entries_for,
    make_opportunity,
    update_fields,
    walk_five_stage_sequence,
)


def _stages(items):
    return [item["stage"] for item in items]


def test_five_segment_sequence_discovery_proposal_negotiation_proposal_won(session, clock):
    """验收 1：discovery → proposal → negotiation → proposal → won，5 段且顺序正确。"""

    opportunity = make_opportunity(session, clock)
    walk_five_stage_sequence(session, clock, opportunity)

    items, _ = get_stage_history(session, org_id=TENANT_ORG, opportunity=opportunity, clock=clock)

    assert len(items) == 5
    assert _stages(items) == ["discovery", "proposal", "negotiation", "proposal", "won"]
    # 前 4 段都有关闭时间，当前段 left_at 为 null
    assert [item["left_at"] is None for item in items] == [False, False, False, False, True]
    # 段与段首尾相接：下一段的 entered_at 就是上一段的 left_at
    for previous, current in zip(items, items[1:]):
        assert current["entered_at"] == previous["left_at"]
    # 时间严格递增
    entered = [item["entered_at"] for item in items]
    assert entered == sorted(entered)
    assert len(set(entered)) == 5


def test_segments_carry_actor_and_reason(session, clock):
    opportunity = make_opportunity(session, clock)
    walk_five_stage_sequence(session, clock, opportunity)
    items, _ = get_stage_history(session, org_id=TENANT_ORG, opportunity=opportunity, clock=clock)

    assert [item["changed_by"] for item in items] == ["alice", "bob", "carol", "bob", "dave"]
    assert items[1]["note"] == "需求确认，进入方案"
    assert items[2]["note"] == "方案通过，进入商务谈判"
    assert items[3]["note"] == "客户要求补充会员权益，退回方案"
    assert items[4]["note"] == "签约并付款"


def test_back_and_reopen_are_listed_in_actual_order(session, clock):
    """won → lost → proposal（重开）：每段都按真实发生顺序出现，不合并、不排序。"""

    opportunity = make_opportunity(session, clock)
    change_stage(session, clock, opportunity, "proposal", advance_days=1)
    change_stage(session, clock, opportunity, "won", advance_days=2)
    change_stage(session, clock, opportunity, "lost", advance_days=3, reason="客户预算冻结")
    change_stage(session, clock, opportunity, "proposal", advance_days=4, reason="预算恢复，重开")

    items, _ = get_stage_history(session, org_id=TENANT_ORG, opportunity=opportunity, clock=clock)
    assert _stages(items) == ["discovery", "proposal", "won", "lost", "proposal"]
    assert items[3]["note"] == "客户预算冻结"
    assert items[4]["note"] == "预算恢复，重开"
    assert items[4]["left_at"] is None


def test_field_only_update_does_not_add_a_segment(session, clock):
    opportunity = make_opportunity(session, clock)
    change_stage(session, clock, opportunity, "proposal", advance_days=1)
    update_fields(session, clock, opportunity, seats_needed=18)

    items, _ = get_stage_history(session, org_id=TENANT_ORG, opportunity=opportunity, clock=clock)
    assert _stages(items) == ["discovery", "proposal"]


def test_same_stage_written_twice_does_not_add_a_segment(session, clock):
    opportunity = make_opportunity(session, clock)
    change_stage(session, clock, opportunity, "proposal", advance_days=1)
    change_stage(session, clock, opportunity, "proposal", advance_days=2)  # 无变化 → 不写历史
    items, _ = get_stage_history(session, org_id=TENANT_ORG, opportunity=opportunity, clock=clock)
    assert len(items) == 2
    assert items[-1]["stage"] == "proposal"


def test_last_segment_matches_current_stage(session, clock):
    opportunity = make_opportunity(session, clock)
    walk_five_stage_sequence(session, clock, opportunity)
    items, _ = get_stage_history(session, org_id=TENANT_ORG, opportunity=opportunity, clock=clock)
    assert items[-1]["stage"] == opportunity.stage == "won"


def test_current_segment_has_no_left_at_and_counts_to_now(session, clock):
    opportunity = make_opportunity(session, clock)
    change_stage(session, clock, opportunity, "proposal", advance_days=2)
    clock.advance(days=3, hours=6)

    items, as_of = get_stage_history(
        session, org_id=TENANT_ORG, opportunity=opportunity, clock=clock
    )
    assert items[-1]["left_at"] is None
    assert items[-1]["days_in_stage"] == 3
    assert as_of == clock.now()
    assert items[0]["days_in_stage"] == 2


def test_missing_create_entry_falls_back_to_opportunity_creation_time(session, clock):
    """历史功能上线前的老数据：没有建单记录也能给出一条历程。"""

    opportunity = make_opportunity(session, clock)
    session.execute(
        update(CrmChangeLog)
        .where(CrmChangeLog.object_id == opportunity.id, CrmChangeLog.action == "create")
        .values(deleted_at=clock.now())
    )
    session.flush()
    change_stage(session, clock, opportunity, "proposal", advance_days=1)

    items, _ = get_stage_history(session, org_id=TENANT_ORG, opportunity=opportunity, clock=clock)
    assert _stages(items) == ["discovery", "proposal"]
    assert items[0]["entered_at"] == to_iso(as_utc(opportunity.created_at))
    assert items[0]["changed_by"] == "alice"


def test_merge_entries_do_not_create_stage_segments(session, clock):
    primary = make_opportunity(session, clock)
    merged = make_opportunity(session, clock, name="星海科技 二期")
    change_stage(session, clock, primary, "proposal", advance_days=1)
    merge_opportunities(session, primary, merged, actor="eve", clock=clock, reason="同客户合并")

    items, _ = get_stage_history(session, org_id=TENANT_ORG, opportunity=primary, clock=clock)
    assert _stages(items) == ["discovery", "proposal"]


def test_stage_history_returns_five_items_over_http(client: TestClient, session, clock):
    opportunity = make_opportunity(session, clock)
    walk_five_stage_sequence(session, clock, opportunity)
    session.commit()

    response = client.get(f"/api/crm/opportunities/{opportunity.id}/stage-history")
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, list)
    assert len(body) == 5
    assert [item["stage"] for item in body] == [
        "discovery", "proposal", "negotiation", "proposal", "won",
    ]
    assert set(body[0]) == {"stage", "entered_at", "left_at", "days_in_stage", "changed_by",
                            "note"}
    assert body[-1]["left_at"] is None
    assert response.headers["X-As-Of"] == to_iso(as_utc(clock.now()))


def test_stage_history_is_org_scoped(session, clock, client: TestClient):
    opportunity = make_opportunity(session, clock)
    session.commit()
    response = client.get(
        f"/api/crm/opportunities/{opportunity.id}/stage-history",
        headers={"X-Org-Id": str(OTHER_ORG)},
    )
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "opportunity_not_found"


def test_stage_history_unknown_id_is_404(client: TestClient):
    response = client.get(f"/api/crm/opportunities/{uuid.uuid4()}/stage-history")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "opportunity_not_found"


def test_load_opportunity_raises_for_other_org(session, clock):
    opportunity = make_opportunity(session, clock)
    with pytest.raises(OpportunityNotFound):
        load_opportunity(session, opportunity.id, org_id=OTHER_ORG)


def test_deleted_opportunity_is_hidden(session, clock, client: TestClient):
    opportunity = make_opportunity(session, clock)
    opportunity.deleted_at = clock.now()
    session.flush()
    session.commit()
    response = client.get(f"/api/crm/opportunities/{opportunity.id}/stage-history")
    assert response.status_code == 404


def test_entries_are_ordered_by_time_then_id(session, clock):
    opportunity = make_opportunity(session, clock)
    change_stage(session, clock, opportunity, "proposal", advance_days=1)
    change_stage(session, clock, opportunity, "negotiation", advance_days=1)
    entries = entries_for(session, opportunity.id)
    keys = [(entry.created_at, entry.id) for entry in entries]
    assert keys == sorted(keys)
