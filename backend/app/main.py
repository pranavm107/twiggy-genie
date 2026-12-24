from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.auth import router as auth_router
from app.api.v1.cart import router as cart_router
from app.api.v1.dishes import router as dishes_router
from app.api.v1.orders import router as orders_router
from app.api.v1.restaurants import router as restaurants_router
from app.api.v1.transactions import router as transactions_router
from app.api.v1.users import router as users_router
from app.core.config import get_settings

settings = get_settings()

app = FastAPI(
    title="Twiggy Genie API",
    description="AI-powered food discovery and commerce platform.",
    version="0.1.0",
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
