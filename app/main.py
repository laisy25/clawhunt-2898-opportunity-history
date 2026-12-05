"""FastAPI 装配。"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.routes import demo_router, router
from app.config import Settings
from app.db import Clock, SystemClock, build_session_factory, create_engine_from_url
from app.errors import AppError
from app.iam import EnvPermissionProvider, PermissionProvider


def create_app(
    settings: Settings | None = None,
    session_factory=None,
    clock: Clock | None = None,
    permission_provider: PermissionProvider | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    if session_factory is None:
        engine = create_engine_from_url(settings.database_url)
        session_factory = build_session_factory(engine)
        app = FastAPI(title="CRM 商机变更历史", version="1.0.0")
        app.state.engine = engine
    else:
        app = FastAPI(title="CRM 商机变更历史", version="1.0.0")

    app.state.settings = settings
    app.state.session_factory = session_factory
    app.state.clock = clock or SystemClock()
    app.state.permission_provider = permission_provider or EnvPermissionProvider(
        settings.iam_default_permissions
    )

    @app.exception_handler(AppError)
    async def app_error_handler(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.payload())

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    if settings.demo_endpoints_enabled:
        app.include_router(demo_router)
    app.include_router(router)
    return app


app = create_app()
