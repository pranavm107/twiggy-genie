import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.auth import router as auth_router
from app.api.v1.cart import router as cart_router
from app.api.v1.conversations import router as conversations_router
from app.api.v1.dishes import router as dishes_router
from app.api.v1.orders import router as orders_router
from app.api.v1.restaurants import router as restaurants_router
from app.api.v1.transactions import router as transactions_router
from app.api.v1.users import router as users_router
from app.core.config import get_settings
from app.mcp.server import mcp_http_app, mcp_server

settings = get_settings()
_lifespan_lock = threading.Lock()
_active_lifespans = 0


@asynccontextmanager
async def lifespan(_fastapi_app: FastAPI):
    global _active_lifespans
    with _lifespan_lock:
        is_owner = _active_lifespans == 0
        _active_lifespans += 1
        if is_owner and getattr(mcp_server.session_manager, "_has_started", False):
            mcp_http_app.reset()

    if is_owner:
        try:
            async with mcp_server.session_manager.run():
                yield
        finally:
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
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(cart_router)
app.include_router(users_router)
app.include_router(restaurants_router)
app.include_router(dishes_router)
app.include_router(transactions_router)
app.include_router(orders_router)
app.include_router(conversations_router)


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


app.mount("/", mcp_http_app)
