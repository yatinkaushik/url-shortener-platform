import logging
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import psycopg
from psycopg_pool import PoolTimeout

logger = logging.getLogger("url_shortener")


class AppError(Exception):
    """Base application error mapped cleanly to HTTP responses."""

    status_code: int = 500
    detail: str = "Internal server error."

    def __init__(self, detail: str | None = None, status_code: int | None = None):
        if detail is not None:
            self.detail = detail
        if status_code is not None:
            self.status_code = status_code
        super().__init__(self.detail)


class ShortLinkNotFoundError(AppError):
    status_code = 404
    detail = "Short URL not found or expired"


class ShortCodeGenerationError(AppError):
    status_code = 503
    detail = "Could not generate a unique short code. Please retry."


class AliasConflictError(AppError):
    status_code = 409
    detail = "This custom alias is already in use. Please choose another."


class AuthenticationError(AppError):
    status_code = 401
    detail = "Authentication required."


class InvalidCredentialsError(AppError):
    status_code = 401
    detail = "Invalid email or password."


class EmailAlreadyRegisteredError(AppError):
    status_code = 409
    detail = "An account with this email already exists."


class CSRFError(AppError):
    status_code = 403
    detail = "Invalid or missing CSRF token."


class DatabaseUnavailableError(AppError):
    status_code = 503
    detail = "Service temporarily unavailable. Please try again."


class RateLimitUnavailableError(AppError):
    status_code = 503
    detail = "Rate limiting temporarily unavailable. Please try again later."


class MigrationError(RuntimeError):
    """Raised when database migration validation or execution fails."""


def register_exception_handlers(app: FastAPI) -> None:
    """Register global exception handlers that prevent internal detail leaks."""

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    @app.exception_handler(PoolTimeout)
    async def handle_pool_timeout(_request: Request, exc: PoolTimeout) -> JSONResponse:
        logger.error("Database connection pool timeout: %s", type(exc).__name__)
        return JSONResponse(
            status_code=503,
            content={"detail": "Service temporarily unavailable. Please try again."},
        )

    @app.exception_handler(psycopg.Error)
    async def handle_psycopg_error(_request: Request, exc: psycopg.Error) -> JSONResponse:
        logger.error("PostgreSQL operation failed: %s", type(exc).__name__)
        return JSONResponse(
            status_code=503,
            content={"detail": "Service temporarily unavailable. Please try again."},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
        logger.error("Unhandled internal error: %s", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error."},
        )
