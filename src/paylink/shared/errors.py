"""One error format for every endpoint.

Every error response is `{"error": {"code": "...", "message": "...", "details": {...}}}`.
Raise an AppError subclass from any layer; the handlers installed by install() turn it into that.
"""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException


class AppError(Exception):
    status = 400
    code = "BAD_REQUEST"

    def __init__(
        self, message: str, *, code: str | None = None, details: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message)

        self.message = message
        self.code = code or self.code
        self.details = details or {}


class Unauthenticated(AppError):
    status = 401
    code = "UNAUTHENTICATED"


class Forbidden(AppError):
    status = 403
    code = "FORBIDDEN"


class NotFound(AppError):
    status = 404
    code = "NOT_FOUND"


class Conflict(AppError):
    status = 409
    code = "CONFLICT"


class Unprocessable(AppError):
    status = 422
    code = "UNPROCESSABLE"


class BadGateway(AppError):
    """A dependency answered badly; nothing was changed on our side."""

    status = 502
    code = "BAD_GATEWAY"


class GatewayTimeout(AppError):
    """A dependency did not answer in time; nothing was changed on our side."""

    status = 504
    code = "GATEWAY_TIMEOUT"


def error_response(
    status: int, code: str, message: str, details: dict[str, Any] | None = None
) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "details": details or {}}}

    return JSONResponse(status_code=status, content=body)


async def handle_app_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, AppError)

    return error_response(error.status, error.code, error.message, error.details)


async def handle_http_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, HTTPException)

    return error_response(error.status_code, "HTTP_ERROR", str(error.detail))


async def handle_validation_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)

    details = {"errors": jsonable_encoder(error.errors())}

    return error_response(422, "VALIDATION_ERROR", "The request is not valid.", details)


def install(app: FastAPI) -> None:
    app.add_exception_handler(AppError, handle_app_error)
    app.add_exception_handler(HTTPException, handle_http_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
