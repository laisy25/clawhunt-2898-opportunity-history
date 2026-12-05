"""冻结时间：days_in_stage 必须与时钟推进的天数严格一致（验收 3）。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.stage_history import get_stage_history
from tests.helpers import T0, TENANT_ORG, change_stage, make_opportunity, update_fields


def test_created_at_uses_the_injected_clock(session, clock):
    opportunity = make_opportunity(session, clock)
    assert opportunity.created_at == T0
    assert opportunity.updated_at == T0


def test_days_in_stage_matches_frozen_clock_advance(session, clock):
    """验收 3：冻结时间推进 N 天，当前段 days_in_stage 就 +N。"""

    opportunity = make_opportunity(session, clock)
    change_stage(session, clock, opportunity, "proposal", advance_days=2)
    items, _ = get_stage_history(session, org_id=TENANT_ORG, opportunity=opportunity, clock=clock)
    assert items[0]["days_in_stage"] == 2
    assert items[1]["days_in_stage"] == 0

    clock.advance(days=3)
    items, _ = get_stage_history(session, org_id=TENANT_ORG, opportunity=opportunity, clock=clock)
    assert items[0]["days_in_stage"] == 2  # 已关闭的段不再增长
    assert items[1]["days_in_stage"] == 3

    clock.advance(days=5)
    items, _ = get_stage_history(session, org_id=TENANT_ORG, opportunity=opportunity, clock=clock)
    assert items[0]["days_in_stage"] == 2
    assert items[1]["days_in_stage"] == 8


def test_partial_day_is_floored(session, clock):
    opportunity = make_opportunity(session, clock)
    change_stage(session, clock, opportunity, "proposal", advance_days=2)
    clock.advance(days=2, hours=23, seconds=59)
    items, _ = get_stage_history(session, org_id=TENANT_ORG, opportunity=opportunity, clock=clock)
    assert items[1]["days_in_stage"] == 2


def test_days_in_stage_is_zero_right_after_entering(session, clock):
    opportunity = make_opportunity(session, clock)
    items, _ = get_stage_history(session, org_id=TENANT_ORG, opportunity=opportunity, clock=clock)
    assert items[-1]["days_in_stage"] == 0


def test_days_in_stage_never_negative_when_clock_moves_backwards(session, clock):
    opportunity = make_opportunity(session, clock)
    change_stage(session, clock, opportunity, "proposal", advance_days=2)
    clock.advance(days=-1)  # 人为回拨，不应出现负数
    items, _ = get_stage_history(session, org_id=TENANT_ORG, opportunity=opportunity, clock=clock)
    assert items[-1]["days_in_stage"] >= 0


def test_sequence_days_are_contiguous_and_sum_to_elapsed(session, clock):
    opportunity = make_opportunity(session, clock)
    change_stage(session, clock, opportunity, "proposal", advance_days=2)
    change_stage(session, clock, opportunity, "negotiation", advance_days=3)
    clock.advance(days=4)

    items, _ = get_stage_history(session, org_id=TENANT_ORG, opportunity=opportunity, clock=clock)
    assert [item["days_in_stage"] for item in items] == [2, 3, 4]
    assert sum(item["days_in_stage"] for item in items) == 9


def test_http_stage_history_uses_the_injected_frozen_clock(client: TestClient, session, clock):
    opportunity = make_opportunity(session, clock)
    change_stage(session, clock, opportunity, "proposal", advance_days=2)
    session.commit()

    first = client.get(f"/api/crm/opportunities/{opportunity.id}/stage-history")
    assert first.json()[-1]["days_in_stage"] == 0

    clock.advance(days=4)
    second = client.get(f"/api/crm/opportunities/{opportunity.id}/stage-history")
    assert second.json()[-1]["days_in_stage"] == 4
    assert second.json()[0]["days_in_stage"] == 2
    assert second.json()[-1]["left_at"] is None


def test_field_update_does_not_change_entered_at(session, clock):
    opportunity = make_opportunity(session, clock)
    change_stage(session, clock, opportunity, "proposal", advance_days=1)
    before, _ = get_stage_history(session, org_id=TENANT_ORG, opportunity=opportunity, clock=clock)
    clock.advance(days=2)
    update_fields(session, clock, opportunity, seats_needed=40)
    after, _ = get_stage_history(session, org_id=TENANT_ORG, opportunity=opportunity, clock=clock)
    assert [item["entered_at"] for item in before] == [item["entered_at"] for item in after]
    assert after[-1]["days_in_stage"] == before[-1]["days_in_stage"] + 2


@pytest.mark.parametrize("offset_days,expected", [(0, 0), (1, 1), (7, 7), (30, 30)])
def test_parametrized_advance(session, clock, offset_days: int, expected: int):
    opportunity = make_opportunity(session, clock)
    clock.advance(days=offset_days)
    items, _ = get_stage_history(session, org_id=TENANT_ORG, opportunity=opportunity, clock=clock)
    assert items[-1]["days_in_stage"] == expected
