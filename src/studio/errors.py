# -*- coding: utf-8 -*-
"""Studio 业务异常。端点负责转成契约错误信封（code 与 ErrorCode 同名）。"""
from __future__ import annotations


class StudioError(Exception):
    """Studio 业务错误基类；``code`` 取契约 ErrorCode 的值。"""

    code = "invalid_request"

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code:
            self.code = code


class StudioNotFound(StudioError):
    code = "not_found"


class StudioConflict(StudioError):
    code = "conflict"


class StudioProviderError(StudioError):
    code = "provider_unavailable"
