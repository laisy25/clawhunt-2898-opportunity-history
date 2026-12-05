"""接口错误：统一 code + HTTP 状态，测试按 code 断言而不是按文案。"""

from __future__ import annotations


class AppError(Exception):
    status_code = 500
    code = "internal_error"

    def __init__(self, message: str = "", *, details: dict | None = None) -> None:
        super().__init__(message or self.code)
        self.message = message or self.code
        self.details = details or {}

    def payload(self) -> dict:
        body = {"code": self.code, "message": self.message}
        body.update(self.details)
        return {"detail": body}


class OpportunityNotFound(AppError):
    status_code = 404
    code = "opportunity_not_found"


class PermissionDenied(AppError):
    status_code = 403
    code = "permission_denied"


class InvalidCursor(AppError):
    status_code = 400
    code = "invalid_cursor"


class UnknownField(AppError):
    status_code = 422
    code = "unknown_field"


class InvalidFieldValue(AppError):
    status_code = 422
    code = "invalid_field_value"


class MergeTargetInvalid(AppError):
    status_code = 400
    code = "merge_target_invalid"
