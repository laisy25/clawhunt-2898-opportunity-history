"""商机合并：主记录与被合并记录各写一条，共用 operation_id。"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.errors import MergeTargetInvalid
from app.models import CrmChangeLog
from app.opportunity_service import merge_opportunities
from tests.helpers import OTHER_ORG, entries_for, make_opportunity


def _entries_by_op(session, operation_id):
    return list(
        session.execute(
            select(CrmChangeLog).where(CrmChangeLog.operation_id == operation_id)
        ).scalars()
    )


def test_merge_writes_one_entry_per_record_sharing_operation_id(session, clock):
    primary = make_opportunity(session, clock)
    merged = make_opportunity(session, clock, name="星海科技 二期")

    primary_entry, merged_entry = merge_opportunities(
        session, primary, merged, actor="eve", clock=clock, reason="同一客户，合并跟进"
    )

    assert primary_entry.id != merged_entry.id
    assert primary_entry.operation_id == merged_entry.operation_id
    assert primary_entry.operation_id is not None
    assert primary_entry.object_id == primary.id
    assert merged_entry.object_id == merged.id
    assert len(_entries_by_op(session, primary_entry.operation_id)) == 2


def test_primary_entry_records_which_record_was_absorbed(session, clock):
    primary = make_opportunity(session, clock)
    merged = make_opportunity(session, clock, name="星海科技 二期")
    primary_entry, _ = merge_opportunities(
        session, primary, merged, actor="eve", clock=clock
    )
    assert primary_entry.action == "merge_in"
    assert primary_entry.after == {"merged_opportunity_id": str(merged.id)}


def test_merged_entry_points_back_to_primary(session, clock):
    primary = make_opportunity(session, clock)
    merged = make_opportunity(session, clock, name="星海科技 二期")
    _, merged_entry = merge_opportunities(session, primary, merged, actor="eve", clock=clock)
    assert merged_entry.action == "merge_into"
    assert merged_entry.after == {"merged_into_id": str(primary.id)}
    assert merged.merged_into_id == primary.id


def test_merge_entries_carry_reason_and_actor(session, clock):
    primary = make_opportunity(session, clock)
    merged = make_opportunity(session, clock, name="星海科技 二期")
    primary_entry, merged_entry = merge_opportunities(
        session, primary, merged, actor="eve", clock=clock, reason="重复录入"
    )
    for entry in (primary_entry, merged_entry):
        assert entry.actor == "eve"
        assert entry.reason == "重复录入"


def test_merge_to_self_is_rejected(session, clock):
    primary = make_opportunity(session, clock)
    with pytest.raises(MergeTargetInvalid) as exc:
        merge_opportunities(session, primary, primary, actor="eve", clock=clock)
    assert exc.value.status_code == 400


def test_second_merge_of_the_same_record_is_rejected(session, clock):
    primary = make_opportunity(session, clock)
    merged = make_opportunity(session, clock, name="星海科技 二期")
    other = make_opportunity(session, clock, name="星海科技 三期")
    merge_opportunities(session, primary, merged, actor="eve", clock=clock)
    with pytest.raises(MergeTargetInvalid):
        merge_opportunities(session, other, merged, actor="eve", clock=clock)


def test_merge_retry_with_same_operation_id_is_idempotent(session, clock):
    primary = make_opportunity(session, clock)
    merged = make_opportunity(session, clock, name="星海科技 二期")
    op = uuid.uuid4()
    first = merge_opportunities(session, primary, merged, actor="eve", clock=clock,
                                operation_id=op)
    second = merge_opportunities(session, primary, merged, actor="eve", clock=clock,
                                 operation_id=op)
    assert [entry.id for entry in first] == [entry.id for entry in second]
    assert len(_entries_by_op(session, op)) == 2


def test_merge_across_orgs_is_rejected(session, clock):
    primary = make_opportunity(session, clock)
    original_org = session.info["org_id"]
    session.info["org_id"] = OTHER_ORG
    try:
        foreign = make_opportunity(session, clock, name="别的组织商机")
    finally:
        session.info["org_id"] = original_org
    with pytest.raises(MergeTargetInvalid):
        merge_opportunities(session, primary, foreign, actor="eve", clock=clock)


def test_merge_http_returns_both_change_ids(client: TestClient, session, clock):
    primary = make_opportunity(session, clock)
    merged = make_opportunity(session, clock, name="星海科技 二期")
    session.commit()

    response = client.post(
        f"/api/crm/opportunities/{primary.id}/merge",
        json={"merged_opportunity_id": str(merged.id), "reason": "重复录入"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["primary_change_id"] != body["merged_change_id"]
    assert body["operation_id"]
    assert body["merged"]["merged_into_id"] == str(primary.id)


def test_merge_http_unknown_target_is_404(client: TestClient, session, clock):
    primary = make_opportunity(session, clock)
    session.commit()
    response = client.post(
        f"/api/crm/opportunities/{primary.id}/merge",
        json={"merged_opportunity_id": str(uuid.uuid4())},
    )
    assert response.status_code == 404


def test_merge_does_not_add_stage_history_segments(session, clock):
    from app.stage_history import get_stage_history
    from tests.helpers import TENANT_ORG, change_stage

    primary = make_opportunity(session, clock)
    merged = make_opportunity(session, clock, name="星海科技 二期")
    change_stage(session, clock, primary, "proposal", advance_days=1)
    merge_opportunities(session, primary, merged, actor="eve", clock=clock)
    items, _ = get_stage_history(session, org_id=TENANT_ORG, opportunity=primary, clock=clock)
    assert [item["stage"] for item in items] == ["discovery", "proposal"]
    assert len(entries_for(session, primary.id)) == 3  # create + stage + merge
