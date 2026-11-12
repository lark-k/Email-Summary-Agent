"""Error code convention: responses carry machine-readable codes only, never display text.

Every error response has the shape `{"error": {"code": "...", "details": [...]}}`, where
`details` is optional. The admin console translates codes into the user's language.
"""

from enum import StrEnum
from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = structlog.get_logger(__name__)


class ErrorCode(StrEnum):
    BAD_REQUEST = "bad_request"
    UNAUTHORIZED = "unauthorized"
    # Sign-in refused: unknown or disabled account.
    LOGIN_FAILED = "login_failed"
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    CONFLICT = "conflict"
    VALIDATION_FAILED = "validation_failed"
    RATE_LIMITED = "rate_limited"
    INTERNAL_ERROR = "internal_error"


_STATUS_CODES: dict[int, ErrorCode] = {
    400: ErrorCode.BAD_REQUEST,
    401: ErrorCode.UNAUTHORIZED,
    403: ErrorCode.FORBIDDEN,
    404: ErrorCode.NOT_FOUND,
    405: ErrorCode.METHOD_NOT_ALLOWED,
    409: ErrorCode.CONFLICT,
    422: ErrorCode.VALIDATION_FAILED,
    429: ErrorCode.RATE_LIMITED,
}


class AppError(Exception):
    """Raised by application code to return an error code to the client."""

    def __init__(
        self,
        code: ErrorCode,
        status_code: int = 400,
        details: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(code.value)
        self.code = code
        self.status_code = status_code
        self.details = details


def error_response(
    code: ErrorCode,
    status_code: int,
    details: list[dict[str, Any]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    error: dict[str, Any] = {"code": code.value}
    if details:
        error["details"] = details
    return JSONResponse({"error": error}, status_code=status_code, headers=headers)


def code_for_status(status_code: int) -> ErrorCode:
    if status_code >= 500:
        return ErrorCode.INTERNAL_ERROR
    return _STATUS_CODES.get(status_code, ErrorCode.BAD_REQUEST)


async def _handle_app_error(request: Request, exc: AppError) -> JSONResponse:
    return error_response(exc.code, exc.status_code, exc.details)


async def _handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    return error_response(code_for_status(exc.status_code), exc.status_code, headers=exc.headers)


async def _handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    details = [
        {"field": ".".join(str(part) for part in err["loc"]), "code": err["type"]}
        for err in exc.errors()
    ]
    return error_response(ErrorCode.VALIDATION_FAILED, 422, details)


async def _handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    # Runs outside the request middleware, so the request id comes from request state.
    request_id = getattr(request.state, "request_id", None)
    logger.exception("unhandled_error", request_id=request_id, path=request.url.path)
    headers = {"X-Request-ID": request_id} if request_id else None
    return error_response(ErrorCode.INTERNAL_ERROR, 500, headers=headers)


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(Exception, _handle_unexpected_error)
