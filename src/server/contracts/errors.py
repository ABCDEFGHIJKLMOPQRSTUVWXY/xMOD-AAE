# -*- coding: utf-8 -*-
"""统一错误信封（P3-01，契约 §7）。

线上形状（HTTP 非 2xx 与 SSE 失败共用）：

    {"code": "provider_timeout", "message": "...", "retryable": true,
     "entityId": "audio-md5-abc123", "detail": "..."}

`detail` 是旧客户端（只读 `detail` 字符串）的兼容键，与 `message` 同值：
只增不改，P5 删除 Qt 后仍是合法冗余字段。
"""
from __future__ import annotations

import logging
from enum import Enum
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from starlette.exceptions import HTTPException as StarletteHTTPException

from .version import is_compatible, CONTRACT_HEADER

logger = logging.getLogger(__name__)


class ErrorCode(str, Enum):
    """错误码集合；改动必须同步 docs/contracts/REFACTOR_CONTRACTS.md §7。"""

    invalid_request = "invalid_request"
    unauthorized = "unauthorized"
    not_found = "not_found"
    conflict = "conflict"
    contract_mismatch = "contract_mismatch"
    provider_unavailable = "provider_unavailable"
    provider_timeout = "provider_timeout"
    internal = "internal"
    cancelled = "cancelled"


HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.invalid_request: 400,
    ErrorCode.unauthorized: 401,
    ErrorCode.not_found: 404,
    ErrorCode.conflict: 409,
    ErrorCode.contract_mismatch: 409,
    ErrorCode.provider_unavailable: 502,
    ErrorCode.provider_timeout: 504,
    ErrorCode.internal: 500,
    ErrorCode.cancelled: 200,
}

RETRYABLE: frozenset[ErrorCode] = frozenset(
    {
        ErrorCode.provider_unavailable,
        ErrorCode.provider_timeout,
        ErrorCode.internal,
    }
)

_STATUS_TO_CODE: dict[int, ErrorCode] = {
    400: ErrorCode.invalid_request,
    401: ErrorCode.unauthorized,
    403: ErrorCode.unauthorized,
    404: ErrorCode.not_found,
    409: ErrorCode.conflict,
    422: ErrorCode.invalid_request,
    500: ErrorCode.internal,
    502: ErrorCode.provider_unavailable,
    503: ErrorCode.provider_unavailable,
    504: ErrorCode.provider_timeout,
}


class ApiError(BaseModel):
    """错误信封本体（fixture: docs/contracts/fixtures/error.v1.json）。"""

    model_config = ConfigDict(title="ApiError")

    code: ErrorCode
    message: str
    retryable: bool
    entityId: str | None = None


class ContractError(Exception):
    """业务层抛错：由处理器转成 ApiError，不经过 HTTPException 的口径猜测。"""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        entity_id: str | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.entity_id = entity_id
        self.status_code = status_code or HTTP_STATUS[code]

    def as_api_error(self) -> ApiError:
        return ApiError(
            code=self.code,
            message=self.message,
            retryable=self.code in RETRYABLE,
            entityId=self.entity_id,
        )


def make_api_error(
    code: ErrorCode, message: str, entity_id: str | None = None
) -> ApiError:
    return ApiError(
        code=code,
        message=message,
        retryable=code in RETRYABLE,
        entityId=entity_id,
    )


def error_body(error: ApiError) -> dict[str, Any]:
    """ApiError → 线上 JSON（附带 legacy `detail` 键）。"""
    body = error.model_dump(mode="json")
    body["detail"] = error.message
    return body


def _code_for_status(status_code: int) -> ErrorCode:
    return _STATUS_TO_CODE.get(status_code, ErrorCode.internal)


def install_error_handlers(app: FastAPI) -> None:
    """挂载全局错误处理器：所有非 2xx 都带统一信封。"""

    @app.exception_handler(ContractError)
    async def _contract_error(_: Request, exc: ContractError) -> JSONResponse:
        return JSONResponse(
            error_body(exc.as_api_error()), status_code=exc.status_code
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _code_for_status(exc.status_code)
        message = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        body = error_body(make_api_error(code, message))
        return JSONResponse(body, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(
        _: Request, exc: RequestValidationError
    ) -> JSONResponse:
        first = (exc.errors() or [{}])[0]
        location = ".".join(str(part) for part in first.get("loc", ()))
        message = f"请求参数不合法：{location} {first.get('msg', '')}".strip()
        body = error_body(make_api_error(ErrorCode.invalid_request, message))
        return JSONResponse(body, status_code=400)

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        # 堆栈只进日志，不回给客户端（契约 §7）。
        logger.exception("未处理异常", exc_info=exc)
        body = error_body(
            make_api_error(ErrorCode.internal, "服务内部错误，请查看服务端日志")
        )
        return JSONResponse(body, status_code=500)


def install_version_guard(app: FastAPI) -> None:
    """契约版本守卫：自报版本不匹配的客户端在进入端点前被 409 拒绝。"""

    @app.middleware("http")
    async def _contract_version_guard(request: Request, call_next):
        path = request.url.path
        # 健康检查与契约协商是基础设施端点：客户端在拿到版本前就要能访问。
        if path.startswith("/api/") and path not in ("/api/health", "/api/contract"):
            raw = request.headers.get(CONTRACT_HEADER) or request.query_params.get(
                "contract"
            )
            if not is_compatible(raw):
                body = error_body(
                    make_api_error(
                        ErrorCode.contract_mismatch,
                        f"客户端契约版本 {raw} 与服务端不兼容，请重新加载页面或升级客户端",
                        entity_id="contract",
                    )
                )
                return JSONResponse(body, status_code=409)
        return await call_next(request)
