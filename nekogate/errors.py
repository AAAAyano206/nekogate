"""异常类型。网关层按 code 映射成 HTTP 状态码。"""

from __future__ import annotations


class GateError(RuntimeError):
    """所有可控错误的基类。"""

    code = "error"
    status = 500

    def __init__(self, message: str, *, code: str = "", status: int = 0) -> None:
        super().__init__(message)
        if code:
            self.code = code
        if status:
            self.status = status


class BadRequest(GateError):
    code = "bad_request"
    status = 400


class Unauthorized(GateError):
    code = "unauthorized"
    status = 401


class Forbidden(GateError):
    code = "forbidden"
    status = 403


class NotFound(GateError):
    code = "not_found"
    status = 404


class Conflict(GateError):
    code = "conflict"
    status = 409


class TooLarge(GateError):
    code = "too_large"
    status = 413


class RateLimited(GateError):
    code = "rate_limited"
    status = 429


class UpstreamError(GateError):
    code = "upstream_error"
    status = 502


class UpstreamTimeout(GateError):
    code = "upstream_timeout"
    status = 504
