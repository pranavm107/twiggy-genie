import asyncio
import logging
import threading
import time
from contextlib import asynccontextmanager, suppress
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from sqlalchemy import text

from app.api.v1.auth import router as auth_router
from app.api.v1.cart import router as cart_router
from app.api.v1.conversations import router as conversations_router
from app.api.v1.dishes import router as dishes_router
from app.api.v1.eval import router as eval_router
from app.api.v1.orders import router as orders_router
from app.api.v1.restaurants import router as restaurants_router
from app.api.v1.transactions import router as transactions_router
from app.api.v1.users import router as users_router
from app.api.v1.webhooks import router as webhooks_router
from app.core.config import get_settings
from app.core.observability import (
    capture_exception_safe,
    configure_logging,
    init_error_reporting,
    request_id_ctx,
)
from app.database.session import engine
from app.mcp.server import mcp_http_app, mcp_server
from app.services.order_simulator import run_order_simulator_loop

settings = get_settings()
configure_logging(is_production=settings.is_production)
init_error_reporting(
    dsn=settings.sentry_dsn,
    environment=settings.sentry_environment or settings.app_env,
    traces_sample_rate=settings.sentry_traces_sample_rate,
)
_req_logger = logging.getLogger("twiggy.http")
_lifespan_lock = threading.Lock()
_active_lifespans = 0


@asynccontextmanager
async def lifespan(_fastapi_app: FastAPI):
    global _active_lifespans
    settings.validate_production_settings()
    with _lifespan_lock:
        is_owner = _active_lifespans == 0
        _active_lifespans += 1
        if is_owner and getattr(mcp_server.session_manager, "_has_started", False):
            mcp_http_app.reset()

    if is_owner:
        sim_stop: asyncio.Event | None = None
        sim_task: asyncio.Task[None] | None = None
        if get_settings().is_order_simulator_enabled:
            sim_stop = asyncio.Event()
            sim_task = asyncio.create_task(run_order_simulator_loop(sim_stop))
        try:
            async with mcp_server.session_manager.run():
                yield
        finally:
            if sim_stop is not None:
                sim_stop.set()
            if sim_task is not None:
                sim_task.cancel()
                with suppress(asyncio.CancelledError):
                    await sim_task
            with _lifespan_lock:
                _active_lifespans -= 1
    else:
        try:
            yield
        finally:
            with _lifespan_lock:
                _active_lifespans -= 1


app = FastAPI(
    title="Twiggy Genie API",
    description="AI-powered food discovery and commerce platform.",
    version="0.1.0",
    lifespan=lifespan,
    docs_url=None if settings.is_production else "/docs",
    redoc_url=None if settings.is_production else "/redoc",
    openapi_url=None if settings.is_production else "/openapi.json",
)

if settings.is_production and settings.allowed_host_list:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_host_list)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
)


@app.middleware("http")
async def observability_and_security_headers(request: Request, call_next):
    req_id = request.headers.get("x-request-id") or str(uuid4())
    token = request_id_ctx.set(req_id)
    t0 = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception as exc:
        capture_exception_safe(exc, context={"method": request.method, "path": request.url.path})
        raise
    finally:
        duration_ms = round((time.perf_counter() - t0) * 1000, 2)
        request_id_ctx.reset(token)

    response.headers["X-Request-ID"] = req_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    if settings.is_production:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

    _req_logger.info(
        "%s %s status=%d duration_ms=%.2f",
        request.method,
        request.url.path,
        response.status_code,
        duration_ms,
    )
    return response


app.include_router(auth_router)
app.include_router(cart_router)
app.include_router(users_router)
app.include_router(restaurants_router)
app.include_router(dishes_router)
app.include_router(transactions_router)
app.include_router(orders_router)
app.include_router(conversations_router)
app.include_router(webhooks_router)
app.include_router(eval_router)


@app.get("/")
async def root():
    return {
        "name": "Twiggy Genie",
        "message": "Welcome to Twiggy Genie API",
        "status": "running",
    }


@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "service": "twiggy-genie-api",
    }


@app.get("/ready")
async def readiness():
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database readiness check failed.",
        ) from exc
    return {
        "status": "ready",
        "database": "ok",
    }


app.mount("/", mcp_http_app)
