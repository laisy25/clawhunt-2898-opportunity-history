"""变更历史接口：游标分页、默认 20 / 最大 100、权限与租户隔离。"""

from __future__ import annotations

import uuid
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.history_view import decode_cursor, encode_cursor
from app.iam import StubIamProvider
from app.tracked_fields import AMOUNT_FIELD
from tests.helpers import change_stage, entries_for, make_opportunity, update_fields


def _history(client: TestClient, opportunity_id, **params):
    return client.get(f"/api/crm/opportunities/{opportunity_id}/history", params=params)


def test_default_limit_is_20(client: TestClient, session, clock):
    opportunity = make_opportunity(session, clock)
    for index in range(25):
        update_fields(session, clock, opportunity, seats_needed=index + 1)
    session.commit()

    response = _history(client, opportunity.id)
    assert response.status_code == 200
    body = response.json()
    assert body["limit"] == 20
    assert len(body["items"]) == 20
    assert body["has_more"] is True
    assert body["next_cursor"]


def test_limit_above_100_is_rejected(client: TestClient, session, clock):
    opportunity = make_opportunity(session, clock)
    session.commit()
    response = _history(client, opportunity.id, limit=101)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "limit_too_large"


def test_limit_zero_is_rejected(client: TestClient, session, clock):
    opportunity = make_opportunity(session, clock)
    session.commit()
    response = _history(client, opportunity.id, limit=0)
    assert response.status_code == 422


def test_cursor_walk_returns_every_entry_exactly_once(client: TestClient, session, clock):
    opportunity = make_opportunity(session, clock)
    for index in range(44):
        update_fields(session, clock, opportunity, seats_needed=index + 1)
    session.commit()
    total = len(entries_for(session, opportunity.id))
    assert total == 45

    seen: list[str] = []
    cursor = None
    pages = 0
    while True:
        params = {"limit": 20}
        if cursor:
            params["cursor"] = cursor
        response = _history(client, opportunity.id, **params)
        assert response.status_code == 200
        body = response.json()
        pages += 1
        seen.extend(item["id"] for item in body["items"])
        if not body["has_more"]:
            assert body["next_cursor"] is None
            break
        cursor = body["next_cursor"]
        assert pages < 10
    assert pages == 3
    assert len(seen) == total
    assert len(set(seen)) == total


def test_history_is_newest_first(client: TestClient, session, clock):
    opportunity = make_opportunity(session, clock)
    update_fields(session, clock, opportunity, seats_needed=5)
    update_fields(session, clock, opportunity, seats_needed=9)
    session.commit()

    body = _history(client, opportunity.id).json()
    created = [datetime.fromisoformat(item["created_at"].replace("Z", "+00:00"))
               for item in body["items"]]
    assert created == sorted(created, reverse=True)
    assert body["items"][0]["changes"]["seats_needed"]["after"] == 9


def test_cursor_is_opaque_and_decodes_to_the_last_row(client: TestClient, session, clock):
    opportunity = make_opportunity(session, clock)
    for index in range(3):
        update_fields(session, clock, opportunity, seats_needed=index + 1)
    session.commit()
    entries = entries_for(session, opportunity.id)
    token = encode_cursor(entries[-1])
    created_at, entry_id = decode_cursor(token)
    assert entry_id == entries[-1].id
    assert created_at == entries[-1].created_at
    assert all(char.isalnum() or char in "-_=" for char in token)
    assert len(token) < 200


def test_invalid_cursor_is_400(client: TestClient, session, clock):
    opportunity = make_opportunity(session, clock)
    session.commit()
    response = _history(client, opportunity.id, cursor="not-a-cursor")
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_cursor"


def test_history_changes_only_contains_changed_fields(client: TestClient, session, clock):
    opportunity = make_opportunity(session, clock)
    update_fields(session, clock, opportunity, seats_needed=7, membership_tier="platinum")
    session.commit()
    item = _history(client, opportunity.id).json()["items"][0]
    assert set(item["changes"]) == {"seats_needed", "membership_tier"}
    assert item["changes"]["seats_needed"] == {"before": 12, "after": 7}
    # 金额字段没变，就不会出现在 changes 里
    assert AMOUNT_FIELD not in item["changes"]


def test_history_item_shape(client: TestClient, session, clock):
    opportunity = make_opportunity(session, clock)
    session.commit()
    item = _history(client, opportunity.id).json()["items"][0]
    assert set(item) == {
        "id", "action", "actor", "reason", "operation_id", "created_at", "before", "after",
        "changes",
    }
    assert item["action"] == "create"
    assert item["actor"] == "alice"


def test_history_requires_read_permission(client: TestClient, session, clock):
    opportunity = make_opportunity(session, clock)
    session.commit()
    client.app.state.permission_provider = StubIamProvider(grants={})
    response = _history(client, opportunity.id)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "permission_denied"
    assert response.json()["detail"]["permission"] == "crm.opportunity.read"


def test_read_permission_is_not_enough_for_write(client: TestClient, session, clock):
    opportunity = make_opportunity(session, clock)
    session.commit()
    client.app.state.permission_provider = StubIamProvider(
        grants={"tester": {"crm.opportunity.read"}}
    )
    response = client.patch(
        f"/api/crm/opportunities/{opportunity.id}", json={"seats_needed": 3}
    )
    assert response.status_code == 403
    assert response.json()["detail"]["permission"] == "crm.opportunity.write"


def test_history_is_org_scoped(client: TestClient, session, clock):
    opportunity = make_opportunity(session, clock)
    session.commit()
    response = client.get(
        f"/api/crm/opportunities/{opportunity.id}/history",
        headers={"X-Org-Id": str(uuid.uuid4())},
    )
    assert response.status_code == 404


def test_invalid_org_header_is_400(client: TestClient, session, clock):
    opportunity = make_opportunity(session, clock)
    session.commit()
    response = client.get(
        f"/api/crm/opportunities/{opportunity.id}/history",
        headers={"X-Org-Id": "not-a-uuid"},
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_tenant_header"


def test_actor_header_is_recorded(client: TestClient, session, clock):
    opportunity = make_opportunity(session, clock)
    session.commit()
    response = client.patch(
        f"/api/crm/opportunities/{opportunity.id}",
        json={"seats_needed": 22, "reason": "扩租"},
        headers={"X-Actor": "tester"},
    )
    assert response.status_code == 200
    entry = response.json()
    assert entry["action"] == "update"
    assert entry["change_id"]
    item = _history(client, opportunity.id).json()["items"][0]
    assert item["actor"] == "tester"
    assert item["reason"] == "扩租"


def test_cursor_page_does_not_skip_equal_timestamps(client: TestClient, session, clock):
    opportunity = make_opportunity(session, clock)
    for index in range(5):
        update_fields(session, clock, opportunity, seats_needed=index + 1)
    session.commit()
    first = _history(client, opportunity.id, limit=2).json()
    second = _history(client, opportunity.id, limit=2, cursor=first["next_cursor"]).json()
    ids = {item["id"] for item in first["items"]} | {item["id"] for item in second["items"]}
    assert len(ids) == 4


def test_stage_change_action_is_named(client: TestClient, session, clock):
    opportunity = make_opportunity(session, clock)
    change_stage(session, clock, opportunity, "proposal", advance_days=1)
    change_stage(session, clock, opportunity, "won", advance_days=1)
    change_stage(session, clock, opportunity, "proposal", advance_days=1)
    session.commit()
    actions = [item["action"] for item in _history(client, opportunity.id).json()["items"]]
    assert actions[0] in {"reopen", "stage_change"}
    assert "close" in actions
