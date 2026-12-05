"""运行配置：全部从环境变量读取，代码里不写任何连接串、密钥或客户信息。"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass, field

DEFAULT_ORG_ID = uuid.UUID("6a1f0d2c-0000-4000-8000-000000000001")
DEFAULT_SITE_ID = uuid.UUID("6a1f0d2c-0000-4000-8000-0000000000a1")


def _str(name: str, default: str) -> str:
    raw = os.environ.get(name)
    return default if raw is None or raw.strip() == "" else raw.strip()


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _uuid(name: str, default: uuid.UUID) -> uuid.UUID:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return uuid.UUID(raw.strip())


def _list(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return tuple(part.strip() for part in raw.split(",") if part.strip())


@dataclass(frozen=True)
class Settings:
    """一个进程一份；测试里由 conftest 直接构造，不读环境。"""

    database_url: str
    default_org_id: uuid.UUID
    default_site_id: uuid.UUID
    default_actor: str
    # IAM 桩：S2-IAM 未合入前，权限由此提供者给（环境 + 请求头），替换点见 README
    iam_default_permissions: tuple[str, ...] = field(
        default=("crm.opportunity.read", "crm.opportunity.write")
    )
    history_page_default: int = 20
    history_page_max: int = 100
    statement_timeout_ms: int = 8000
    demo_endpoints_enabled: bool = True

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=_str(
                "CRM_DATABASE_URL",
                "postgresql+psycopg://postgres@127.0.0.1:5432/crm",
            ),
            default_org_id=_uuid("CRM_DEFAULT_ORG_ID", DEFAULT_ORG_ID),
            default_site_id=_uuid("CRM_DEFAULT_SITE_ID", DEFAULT_SITE_ID),
            default_actor=_str("CRM_DEFAULT_ACTOR", "system"),
            iam_default_permissions=_list(
                "CRM_IAM_DEFAULT_PERMISSIONS",
                ("crm.opportunity.read", "crm.opportunity.write"),
            ),
            history_page_default=_int("CRM_HISTORY_PAGE_DEFAULT", 20),
            history_page_max=_int("CRM_HISTORY_PAGE_MAX", 100),
            statement_timeout_ms=_int("CRM_STATEMENT_TIMEOUT_MS", 8000),
            demo_endpoints_enabled=_str("CRM_DEMO_ENDPOINTS", "1").lower()
            in {"1", "true", "yes", "on"},
        )
