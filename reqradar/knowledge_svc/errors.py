"""领域异常定义。

用户输入错误与内部实现错误必须可区分：只有领域异常（UserInputError /
ForbiddenError / NotFoundError / ConflictError / UnauthorizedError）的文案可以
透出给调用方；普通 `ValueError`（第三方库/内部实现）一律走通用错误信息，
避免泄漏 SQL、DSN、内部路径等细节。

各异常携带稳定 `code`（由 API 层映射 HTTP 状态码与统一错误结构
`{error: {code, message, details?}}`）。
"""

from __future__ import annotations

from typing import Any


class KnowledgeError(Exception):
    """knowledge-service 领域异常基类。"""

    code: str = "KNOWLEDGE_ERROR"
    http_status: int = 500

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        self.details: dict[str, Any] | None
        if details is not None:
            self.details = details
        else:
            self.details = None
        if http_status is not None:
            self.http_status = http_status


class UserInputError(KnowledgeError, ValueError):
    """调用方输入不合法，文案可安全透出给 Agent/调用方。"""

    code = "INVALID_INPUT"
    http_status = 400


class UnauthorizedError(KnowledgeError):
    """内部服务凭据/Principal token 缺失、无效或过期。"""

    code = "UNAUTHORIZED"
    http_status = 401


class ForbiddenError(KnowledgeError):
    """调用方已认证但无权访问目标项目或执行该操作。"""

    code = "FORBIDDEN"
    http_status = 403


class NotFoundError(KnowledgeError):
    """目标资源不存在或对当前 Principal 不可见。"""

    code = "NOT_FOUND"
    http_status = 404


class ConflictError(KnowledgeError):
    """状态冲突（如版本不匹配、批次状态不可转换、重复资源等）。"""

    code = "CONFLICT"
    http_status = 409


class ServiceUnavailableError(KnowledgeError):
    """依赖服务（如 embedding）不可用或健康检查未通过。"""

    code = "SERVICE_UNAVAILABLE"
    http_status = 503
