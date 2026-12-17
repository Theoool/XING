"""统一错误契约（RFC 9457 problem+json）与数据库错误映射。

两条原则：

1. 错误必须用真实 HTTP 状态码。返回 200 + {"error": ...} 会让网关、监控、
   重试策略、缓存、以及 OpenAPI 生成的前端客户端全部失效。
2. 数据库约束冲突不能变成 500。唯一冲突、外键、CHECK、RLS 拒绝都有明确语义，
   前端需要据此决定是「提示用户改输入」还是「弹权限提示」。
"""

from __future__ import annotations

from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError

log = structlog.get_logger(__name__)

PROBLEM_CONTENT_TYPE = "application/problem+json"
PROBLEM_TYPE_BASE = "https://xing.local/errors/"


class ApiError(Exception):
    """业务错误。路由和服务层统一抛这个，由下面的 handler 转成 problem+json。"""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


class NonRetryableError(Exception):
    """确定性的失败：重试不会改变结果。

    worker 的重试逻辑默认对所有异常一视同仁，但预算耗尽、输入非法这类错误
    重试一万次也是同一个结局 —— 只会烧钱、堵队列，并让真正的失败原因淹没在
    重试记录里。抛本类（或它的子类）直接进 FAILED，不进 RETRYING。
    """

    #: 落库到 tasks.error.code / agent_runs.error.code 的稳定标识
    code: str = "NON_RETRYABLE"

    def __init__(self, message: str = "", *, code: str | None = None) -> None:
        super().__init__(message or self.code)
        if code is not None:
            self.code = code


def problem_response(
    *,
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {
        "type": f"{PROBLEM_TYPE_BASE}{code.lower()}",
        "title": code,
        "status": status_code,
        "detail": message,
        "code": code,
    }
    if details:
        body["details"] = details
    return JSONResponse(status_code=status_code, content=body, media_type=PROBLEM_CONTENT_TYPE)


def _sqlstate(exc: DBAPIError) -> str | None:
    """从驱动异常里取 SQLSTATE。

    asyncpg 的异常会先被 SQLAlchemy 的 DBAPI 适配层包一层，所以既要看 orig，
    也要看它的 __cause__。不同版本暴露的属性名不一致（sqlstate / pgcode）。
    """
    orig = exc.orig
    for obj in (orig, getattr(orig, "__cause__", None)):
        if obj is None:
            continue
        for attr in ("sqlstate", "pgcode", "code"):
            value = getattr(obj, attr, None)
            if isinstance(value, str) and len(value) == 5 and value.isalnum():
                return value.upper()
    return None


def _constraint(exc: DBAPIError) -> str | None:
    orig = exc.orig
    for obj in (orig, getattr(orig, "__cause__", None)):
        value = getattr(obj, "constraint_name", None)
        if isinstance(value, str) and value:
            return value
    return None


# SQLSTATE -> (状态码, 错误码, 面向用户的说明)
_SQLSTATE_MAP: dict[str, tuple[int, str, str]] = {
    "23505": (409, "CONFLICT", "资源已存在或违反唯一约束"),
    "23503": (422, "FOREIGN_KEY_VIOLATION", "引用的对象不存在"),
    "23502": (422, "NOT_NULL_VIOLATION", "缺少必填字段"),
    "23514": (422, "CONSTRAINT_VIOLATION", "违反业务约束"),
    "42501": (403, "WORKSPACE_FORBIDDEN", "当前用户无权访问该工作区"),
}


async def _dbapi_handler(_request: Request, exc: DBAPIError) -> JSONResponse:
    state = _sqlstate(exc)
    constraint = _constraint(exc)
    raw_message = str(exc.orig).lower()

    # PostgreSQL 的 RLS 拒绝和「角色缺 table/function/sequence 权限」共用
    # SQLSTATE 42501，但两者不是一回事：前者是用户越权（403），后者是部署
    # 漏授角色权限（500）。不拆开就会把基础设施故障伪装成“无权访问工作区”。
    if state == "42501" and "permission denied for " in raw_message:
        log.error("db.role_privilege_missing", error=str(exc.orig), exc_info=exc)
        return problem_response(
            status_code=500,
            code="DATABASE_PERMISSION_DENIED",
            message="数据库角色权限配置不完整",
            details={"sqlstate": state},
        )

    if state in _SQLSTATE_MAP:
        status_code, code, message = _SQLSTATE_MAP[state]
        details: dict[str, Any] = {}
        if constraint:
            details["constraint"] = constraint
        # 唯一冲突是我们最常靠约束兜底的场景（幂等、并发），给到 warning 级别，
        # 便于排查「前端说没成功，库里其实已经有了」。
        log.warning("db.constraint_violation", sqlstate=state, constraint=constraint)
        return problem_response(
            status_code=status_code, code=code, message=message, details=details or None
        )

    # 未知 SQL 错误：完整记日志，对外不泄露 SQL 文本。
    log.error("db.error", sqlstate=state, error=str(exc.orig), exc_info=exc)
    return problem_response(
        status_code=500,
        code="DATABASE_ERROR",
        message="数据库执行失败",
        details={"sqlstate": state} if state else None,
    )


async def _api_error_handler(_request: Request, exc: ApiError) -> JSONResponse:
    return problem_response(
        status_code=exc.status_code,
        code=exc.code,
        message=exc.message,
        details=exc.details or None,
    )


async def _non_retryable_handler(_request: Request, exc: NonRetryableError) -> JSONResponse:
    """把 Agent 的确定性失败翻译成可读的 HTTP 错误。

    这类错误此前会落到 FastAPI 默认的 500：用户看到「服务器错误」，日志里
    却是一句「模型连接不可用」。BYOK 上线后，配置错误会变多，必须让前端
    能把它和真正的 500 区分开。
    """
    code = str(exc.code or "NON_RETRYABLE")
    if code in {
        "MODEL_RESOLUTION_ERROR",
        "MODEL_CONNECTION_UNAVAILABLE",
        "MODEL_KEY_DECRYPT_FAILED",
        "CHAT_MODEL_MISSING",
        "EMBEDDING_MODEL_MISSING",
        "EMBEDDING_DIM_UNSUPPORTED",
    }:
        status_code = 503
    elif code in {"BUDGET_EXCEEDED", "STEP_BUDGET_EXCEEDED", "RUN_NOT_RUNNING"}:
        status_code = 409
    else:
        status_code = 422
    return problem_response(
        status_code=status_code,
        code=code,
        message=str(exc) or code,
    )


async def _validation_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """把 Pydantic 的校验错误压成稳定结构，前端不用解析 FastAPI 的嵌套 loc。"""
    fields = [
        {
            "field": ".".join(str(part) for part in err.get("loc", ()) if part != "body"),
            "message": err.get("msg", ""),
        }
        for err in exc.errors()
    ]
    return problem_response(
        status_code=422,
        code="VALIDATION_ERROR",
        message="请求参数校验失败",
        details={"fields": fields},
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(NonRetryableError, _non_retryable_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, _validation_handler)  # type: ignore[arg-type]
    app.add_exception_handler(DBAPIError, _dbapi_handler)  # type: ignore[arg-type]
