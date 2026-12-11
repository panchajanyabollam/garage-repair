"""Maps service errors to HTTP responses: {"error": {"code", "message"}}."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.core.config.effective import InvalidConfigError
from app.core.services.errors import ServiceError


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ServiceError)
    async def service_error(_: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse(
            {"error": {"code": exc.code, "message": exc.message}}, status_code=exc.status_code
        )

    @app.exception_handler(InvalidConfigError)
    async def invalid_config(_: Request, exc: InvalidConfigError) -> JSONResponse:
        return JSONResponse({"error": {"code": "invalid_config", "message": str(exc)}}, status_code=422)

    @app.exception_handler(LookupError)
    async def not_found(_: Request, exc: LookupError) -> JSONResponse:
        return JSONResponse({"error": {"code": "not_found", "message": str(exc)}}, status_code=404)
