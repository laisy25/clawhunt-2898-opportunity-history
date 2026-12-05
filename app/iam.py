"""权限：本单只声明权限码 crm.opportunity.read（写入口另用 .write），IAM 由 S2-IAM 提供。

S2-IAM 未合入前用可替换的桩：
- `EnvPermissionProvider`：默认权限来自环境（CRM_IAM_DEFAULT_PERMISSIONS），
  并接受请求头 `X-Actor-Permissions`（逗号分隔）模拟已登录用户的权限集合；
- `StubIamProvider`：测试与联调用的显式授权表。

接真 IAM 时只替换 `create_app(permission_provider=...)` 传入的对象，
路由与业务代码不动（依赖接口见下方 Protocol）。
"""

from __future__ import annotations

from typing import Mapping, Protocol, runtime_checkable

READ_PERMISSION = "crm.opportunity.read"
WRITE_PERMISSION = "crm.opportunity.write"


@runtime_checkable
class PermissionProvider(Protocol):
    def resolve(self, *, actor: str, headers: Mapping[str, str]) -> frozenset[str]: ...


class EnvPermissionProvider:
    """默认权限 + 请求头覆盖：X-Actor-Permissions: crm.opportunity.read,crm.opportunity.write"""

    def __init__(self, defaults: tuple[str, ...]) -> None:
        self._defaults = frozenset(defaults)

    def resolve(self, *, actor: str, headers: Mapping[str, str]) -> frozenset[str]:
        raw = headers.get("x-actor-permissions")
        if raw is None:
            return self._defaults
        return frozenset(part.strip() for part in raw.split(",") if part.strip())


class StubIamProvider:
    """显式授权表：{actor: {permission, ...}}；未列出的 actor 用 default_permissions。"""

    def __init__(
        self,
        grants: dict[str, set[str]] | None = None,
        default_permissions: set[str] | None = None,
    ) -> None:
        self._grants = {actor: frozenset(code) for actor, code in (grants or {}).items()}
        self._default = frozenset(default_permissions or set())

    def resolve(self, *, actor: str, headers: Mapping[str, str]) -> frozenset[str]:
        return self._grants.get(actor, self._default)
