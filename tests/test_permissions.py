"""权限与装配：IAM 桩可替换、权限码生效、演示入口可关闭。"""

from __future__ import annotations

from dataclasses import replace

from fastapi.testclient import TestClient

from app.iam import EnvPermissionProvider, StubIamProvider
from app.main import create_app
from tests.helpers import make_opportunity


def test_env_provider_returns_defaults():
    provider = EnvPermissionProvider(("crm.opportunity.read",))
    assert provider.resolve(actor="anyone", headers={}) == frozenset({"crm.opportunity.read"})


def test_env_provider_allows_header_override():
    provider = EnvPermissionProvider(("crm.opportunity.read",))
    granted = provider.resolve(
        actor="u1", headers={"x-actor-permissions": "crm.opportunity.write, crm.other"}
    )
    assert granted == frozenset({"crm.opportunity.write", "crm.other"})


def test_stub_provider_is_per_actor():
    provider = StubIamProvider(
        grants={"alice": {"crm.opportunity.read"}},
        default_permissions={"crm.opportunity.write"},
    )
    assert provider.resolve(actor="alice", headers={}) == frozenset({"crm.opportunity.read"})
    assert provider.resolve(actor="bob", headers={}) == frozenset({"crm.opportunity.write"})


def test_header_permission_drives_access(client: TestClient, session, clock):
    opportunity = make_opportunity(session, clock)
    session.commit()
    client.app.state.permission_provider = EnvPermissionProvider(("crm.opportunity.read",))

    ok = client.get(f"/api/crm/opportunities/{opportunity.id}/stage-history")
    assert ok.status_code == 200

    denied = client.get(
        f"/api/crm/opportunities/{opportunity.id}/stage-history",
        headers={"X-Actor-Permissions": "crm.other"},
    )
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "permission_denied"


def test_healthz_is_public(client: TestClient):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_demo_endpoints_can_be_disabled(settings, factory, clock, permissions):
    disabled = replace(settings, demo_endpoints_enabled=False)
    app = create_app(
        settings=disabled,
        session_factory=factory,
        clock=clock,
        permission_provider=StubIamProvider(grants=permissions),
    )
    with TestClient(app) as client:
        assert client.post("/api/crm/opportunities", json={"name": "x"}).status_code in {404, 405}
        # 只读接口仍然在
        read = client.get("/api/crm/opportunities/00000000-0000-0000-0000-000000000000/history")
        assert read.status_code == 404
        assert read.json()["detail"]["code"] == "opportunity_not_found"


def test_app_error_is_rendered_with_code(client: TestClient):
    response = client.get("/api/crm/opportunities/not-a-uuid/stage-history")
    assert response.status_code == 422  # FastAPI 路径参数校验


def test_stage_history_permission_checked_before_lookup(client: TestClient):
    """无权限时不泄露商机是否存在：先 403，而不是先 404。"""

    client.app.state.permission_provider = StubIamProvider(grants={})
    response = client.get("/api/crm/opportunities/00000000-0000-0000-0000-000000000000/history")
    assert response.status_code == 403


def test_create_endpoint_rejects_unknown_field(client: TestClient):
    response = client.post("/api/crm/opportunities", json={"name": "x", "secret_score": 1})
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unknown_field"
