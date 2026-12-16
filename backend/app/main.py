import asyncio
import contextlib
import logging
import time
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.auth import router as auth_router
from app.api.cars import router as cars_router
from app.api.conversations import router as conversations_router
from app.api.documents import router as documents_router
from app.api.preferences import router as preferences_router
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.logging import (
    bind_request_id,
    configure_logging,
    log_event,
    reset_request_id,
)
from app.schemas.errors import ErrorResponse
from app.services import health as health_service

configure_logging()
logger = logging.getLogger("cariq.http")

@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    task = None
    if settings.reconcile_enabled:
        from app.core.db import SessionLocal
        from app.services.reconcile import reconcile_forever

        task = asyncio.create_task(
            reconcile_forever(SessionLocal, settings.reconcile_interval_seconds)
        )
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


app = FastAPI(
    lifespan=lifespan,
    title="CarIQ Lite API",
    openapi_url="/api/openapi.json",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    swagger_ui_oauth2_redirect_url="/api/docs/oauth2-redirect",
)


@app.exception_handler(AppError)
async def app_error_handler(_: Request, error: AppError) -> JSONResponse:
    return JSONResponse(
        status_code=error.status_code,
        content=ErrorResponse(
            detail=error.detail, code=error.code, retryable=error.retryable
        ).model_dump(mode="json"),
        headers=error.headers,
    )


app.include_router(auth_router, prefix="/api")
app.include_router(cars_router, prefix="/api")
app.include_router(documents_router, prefix="/api")
app.include_router(conversations_router, prefix="/api")
app.include_router(preferences_router, prefix="/api")


@app.get("/api/health", tags=["health"], response_model=None)
async def health() -> dict[str, str] | JSONResponse:
    if not await health_service.database_is_healthy():
        return JSONResponse(
            status_code=503,
            content={"detail": "Service is temporarily unavailable."},
        )
    return {"status": "ok"}


@app.middleware("http")
async def request_logging(request: Request, call_next):
    # Server-generated so clients cannot forge correlation ids.
    request_id = str(uuid4())
    request.state.request_id = request_id
    token = bind_request_id(request_id)
    started = time.perf_counter()
    status_code = 500
    try:
        try:
            response = await call_next(request)
            status_code = response.status_code
        except Exception as error:
            logger.error(
                "Unhandled request exception (type=%s, request_id=%s)",
                type(error).__name__,
                request_id,
                exc_info=(Exception, Exception("Unhandled request exception"), error.__traceback__),
            )
            response = JSONResponse(
                status_code=500,
                content={"detail": "Internal server error."},
            )
        response.headers["X-Request-ID"] = request_id
        log_event(
            logger,
            "http_request",
            method=request.method,
            path=request.url.path,
            status=status_code,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
        )
        return response
    finally:
        reset_request_id(token)
