"""请求作用域依赖：租户上下文、会话、权限、分页上限。"""

from __future__ import annotations

import uuid
from typing import Iterator

from fastapi import Depends, HTTPException, Query, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import Clock
from app.errors import PermissionDenied
from app.iam import PermissionProvider


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_clock(request: Request) -> Clock:
    return request.app.state.clock


def get_permission_provider(request: Request) -> PermissionProvider:
    return request.app.state.permission_provider


def _header_uuid(request: Request, name: str, default: uuid.UUID) -> uuid.UUID:
    raw = request.headers.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return uuid.UUID(raw.strip())
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": "invalid_tenant_header", "header": name, "value": raw[:64]},
        ) from exc


def get_org_id(request: Request, settings: Settings = Depends(get_settings)) -> uuid.UUID:
    return _header_uuid(request, "X-Org-Id", settings.default_org_id)


def get_site_id(request: Request, settings: Settings = Depends(get_settings)) -> uuid.UUID:
    return _header_uuid(request, "X-Site-Id", settings.default_site_id)


def get_actor(request: Request, settings: Settings = Depends(get_settings)) -> str:
    raw = request.headers.get("X-Actor")
    return raw.strip() if raw and raw.strip() else settings.default_actor


def get_session(
    request: Request,
    settings: Settings = Depends(get_settings),
    org_id: uuid.UUID = Depends(get_org_id),
    site_id: uuid.UUID = Depends(get_site_id),
    actor: str = Depends(get_actor),
) -> Iterator[Session]:
    """每请求一个会话：租户与时钟写进 session.info，事务在出口提交/回滚。"""

    factory = request.app.state.session_factory
    session: Session = factory()
    session.info.update(
        {
            "org_id": org_id,
            "site_id": site_id,
            "actor": actor,
            "clock": request.app.state.clock,
        }
    )
    try:
        session.execute(text(f"SET LOCAL statement_timeout = {int(settings.statement_timeout_ms)}"))
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def require_permission(permission: str):
    """依赖工厂：权限码不在请求主体权限集合里就 403（code=permission_denied）。"""

    def dependency(
        request: Request,
        actor: str = Depends(get_actor),
        provider: PermissionProvider = Depends(get_permission_provider),
    ) -> None:
        granted = provider.resolve(actor=actor, headers=request.headers)
        if permission not in granted:
            raise PermissionDenied(
                "缺少权限码",
                details={"permission": permission, "actor": actor},
            )

    return dependency


def get_page_limit(
    settings: Settings = Depends(get_settings),
    limit: int | None = Query(default=None, ge=1, description="每页条数，默认 20，最大 100"),
) -> int:
    value = settings.history_page_default if limit is None else limit
    if value > settings.history_page_max:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "limit_too_large",
                "message": f"limit 不能超过 {settings.history_page_max}",
                "limit": value,
            },
        )
    return value
