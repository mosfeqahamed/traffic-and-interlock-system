"""Uniform error envelope: {"error": {"code", "message", "details"}}."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.domain.errors import (
    CommandRejected,
    DomainError,
    InvalidConfig,
    InvalidRequest,
    JunctionExists,
    JunctionNotFound,
    SafetyViolation,
)

log = logging.getLogger("interlock.api")

STATUS = {
    JunctionNotFound: 404,
    JunctionExists: 409,
    CommandRejected: 409,
    SafetyViolation: 409,
    InvalidConfig: 422,
    InvalidRequest: 422,
}


def _envelope(status: int, code: str, message: str, details=None) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message, "details": details or {}}})


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        errors = jsonable_encoder(exc.errors(), custom_encoder={Exception: str})
        first = errors[0] if errors else {}
        loc = ".".join(str(p) for p in first.get("loc", []) if p != "body")
        return _envelope(422, "VALIDATION_ERROR", f"{loc}: {first.get('msg', 'invalid request')}".strip(": "), {"errors": errors})

    @app.exception_handler(DomainError)
    async def _domain(_: Request, exc: DomainError):
        status = next((s for cls, s in STATUS.items() if isinstance(exc, cls)), 400)
        return _envelope(status, exc.code, exc.message, exc.details)

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception):  # pragma: no cover
        log.exception("unhandled error")
        return _envelope(500, "INTERNAL_ERROR", "internal server error")
