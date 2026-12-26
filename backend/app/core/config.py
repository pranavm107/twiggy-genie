import ipaddress
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT_ENV = Path(__file__).resolve().parents[3] / ".env"


def normalize_postgres_url(url: str) -> str:
    """Normalize PostgreSQL URLs to use the psycopg 3 SQLAlchemy dialect."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def is_neon_pooled_url(url: str) -> bool:
    """Return True when the URL targets a Neon PgBouncer pooled endpoint."""
    host_part = url.split("@", 1)[-1].split("/", 1)[0].split(":", 1)[0].lower()
    return "-pooler." in host_part and host_part.endswith(".neon.tech")


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=str(_ROOT_ENV) if _ROOT_ENV.exists() else ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = Field(default="development", alias="APP_ENV")
    app_name: str = Field(default="Twiggy Genie", alias="APP_NAME")

    database_url: str = Field(
        default="postgresql+psycopg://twiggy_app:local_app_dev_password@localhost:5433/twiggy_genie",
        alias="DATABASE_URL",
    )

    @field_validator("database_url", mode="before")
    @classmethod
    def _normalize_database_url(cls, value: str) -> str:
        if isinstance(value, str):
            return normalize_postgres_url(value.strip())
        return value
    db_pool_size: int = Field(default=5, alias="DB_POOL_SIZE")
    db_max_overflow: int = Field(default=10, alias="DB_MAX_OVERFLOW")
    db_pool_timeout: int = Field(default=30, alias="DB_POOL_TIMEOUT")
    db_pool_recycle: int = Field(default=1800, alias="DB_POOL_RECYCLE")
    db_statement_timeout_ms: int = Field(default=15000, alias="DB_STATEMENT_TIMEOUT_MS")

    secret_key: str = Field(default="dev-only-insecure-change-me", alias="SECRET_KEY")
    access_token_expire_minutes: int = Field(default=15, alias="ACCESS_TOKEN_EXPIRE_MINUTES")
    refresh_token_expire_days: int = Field(default=7, alias="REFRESH_TOKEN_EXPIRE_DAYS")
    refresh_cookie_name: str = "tg_refresh_token"
    refresh_cookie_samesite: Literal["lax", "strict", "none"] = Field(
        default="lax", alias="REFRESH_COOKIE_SAMESITE"
    )
    auth_rate_limit_max_requests: int = Field(default=10, alias="AUTH_RATE_LIMIT_MAX_REQUESTS")
    auth_rate_limit_window_seconds: int = Field(default=60, alias="AUTH_RATE_LIMIT_WINDOW_SECONDS")
    eval_rate_limit_max_requests: int = Field(default=60, alias="EVAL_RATE_LIMIT_MAX_REQUESTS")
    eval_rate_limit_window_seconds: int = Field(default=60, alias="EVAL_RATE_LIMIT_WINDOW_SECONDS")

    @field_validator("refresh_cookie_samesite", mode="before")
    @classmethod
    def _normalize_refresh_cookie_samesite(cls, value: str) -> str:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @model_validator(mode="after")
    def _validate_cookie_security(self) -> "Settings":
        if self.refresh_cookie_samesite == "none" and not self.is_production:
            raise ValueError(
                "REFRESH_COOKIE_SAMESITE=none requires APP_ENV=production (HTTPS Secure=True)."
            )
        return self

    sse_max_duration_seconds: int = Field(default=300, alias="SSE_MAX_DURATION_SECONDS")
    sse_poll_interval_seconds: float = Field(default=1.0, alias="SSE_POLL_INTERVAL_SECONDS")

    order_simulator_enabled: bool | None = Field(default=None, alias="ORDER_SIMULATOR_ENABLED")
    order_simulator_poll_seconds: float = Field(default=5.0, alias="ORDER_SIMULATOR_POLL_SECONDS")
    order_simulator_step_seconds: float = Field(default=15.0, alias="ORDER_SIMULATOR_STEP_SECONDS")

    outbox_poll_interval_seconds: float = Field(default=2.0, alias="OUTBOX_POLL_INTERVAL_SECONDS")
    outbox_batch_size: int = Field(default=20, alias="OUTBOX_BATCH_SIZE")
    outbox_processing_timeout_seconds: int = Field(
        default=60, alias="OUTBOX_PROCESSING_TIMEOUT_SECONDS"
    )

    llm_base_url: str = Field(default="", alias="LLM_BASE_URL")
    llm_api_key: str = Field(default="", alias="LLM_API_KEY")
    llm_model: str = Field(default="", alias="LLM_MODEL")
    llm_timeout_seconds: float = Field(default=30.0, alias="LLM_TIMEOUT_SECONDS")
    llm_max_retries: int = Field(default=1, alias="LLM_MAX_RETRIES")

    # Zero-cost multi-provider LLM configuration (Gemini -> Groq -> OpenRouter :free -> Ollama)
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-3.5-flash-lite", alias="GEMINI_MODEL")
    gemini_daily_budget: int = Field(default=1500, alias="GEMINI_DAILY_BUDGET")

    groq_api_key: str = Field(default="", alias="GROQ_API_KEY")
    groq_model: str = Field(default="openai/gpt-oss-20b", alias="GROQ_MODEL")
    groq_daily_budget: int = Field(default=100, alias="GROQ_DAILY_BUDGET")

    openrouter_api_key: str = Field(default="", alias="OPENROUTER_API_KEY")
    openrouter_model: str = Field(default="openrouter/free", alias="OPENROUTER_MODEL")
    openrouter_daily_budget: int = Field(default=200, alias="OPENROUTER_DAILY_BUDGET")

    ollama_base_url: str = Field(default="", alias="OLLAMA_BASE_URL")
    ollama_model: str = Field(default="", alias="OLLAMA_MODEL")

    llm_cooldown_seconds: float = Field(default=60.0, alias="LLM_COOLDOWN_SECONDS")
    llm_auth_cooldown_seconds: float = Field(default=3600.0, alias="LLM_AUTH_COOLDOWN_SECONDS")
    llm_allow_paid: bool = Field(default=False, alias="LLM_ALLOW_PAID")
    agent_max_tool_calls_per_turn: int = Field(default=4, alias="AGENT_MAX_TOOL_CALLS_PER_TURN")
    agent_max_history_messages: int = Field(default=20, alias="AGENT_MAX_HISTORY_MESSAGES")

    cors_origins: str = Field(default="http://localhost:5173", alias="CORS_ORIGINS")
    allowed_hosts: str = Field(default="localhost,127.0.0.1,testserver", alias="ALLOWED_HOSTS")
    trusted_proxies: str = Field(default="", alias="TRUSTED_PROXIES")

    # External integrations (optional; safe fallbacks or fail-closed when unconfigured)
    maps_provider: str = Field(default="simulated", alias="MAPS_PROVIDER")
    maps_api_key: str = Field(default="", alias="MAPS_API_KEY")
    maps_timeout_seconds: float = Field(default=5.0, alias="MAPS_TIMEOUT_SECONDS")

    payment_provider: str = Field(default="disabled", alias="PAYMENT_PROVIDER")
    razorpay_key_id: str = Field(default="", alias="RAZORPAY_KEY_ID")
    razorpay_key_secret: str = Field(default="", alias="RAZORPAY_KEY_SECRET")
    razorpay_webhook_secret: str = Field(default="", alias="RAZORPAY_WEBHOOK_SECRET")

    email_provider: str = Field(default="disabled", alias="EMAIL_PROVIDER")
    resend_api_key: str = Field(default="", alias="RESEND_API_KEY")
    email_from_address: str = Field(default="", alias="EMAIL_FROM_ADDRESS")

    whatsapp_provider: str = Field(default="disabled", alias="WHATSAPP_PROVIDER")
    twilio_account_sid: str = Field(default="", alias="TWILIO_ACCOUNT_SID")
    twilio_auth_token: str = Field(default="", alias="TWILIO_AUTH_TOKEN")
    twilio_whatsapp_from: str = Field(default="", alias="TWILIO_WHATSAPP_FROM")

    sentry_dsn: str = Field(default="", alias="SENTRY_DSN")
    sentry_environment: str = Field(default="", alias="SENTRY_ENVIRONMENT")
    sentry_traces_sample_rate: float = Field(default=0.1, alias="SENTRY_TRACES_SAMPLE_RATE")

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def allowed_host_list(self) -> list[str]:
        return [host.strip() for host in self.allowed_hosts.split(",") if host.strip()]

    @property
    def trusted_proxy_networks(
        self,
    ) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
        networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        for entry in self.trusted_proxies.split(","):
            raw = entry.strip()
            if raw:
                networks.append(ipaddress.ip_network(raw, strict=False))
        return networks

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    @property
    def is_order_simulator_enabled(self) -> bool:
        """Enable order simulator by default in development; honor explicit flag elsewhere."""
        if self.order_simulator_enabled is not None:
            return self.order_simulator_enabled
        return self.app_env.lower() == "development"

    def validate_production_settings(self) -> None:
        """Fail fast on insecure defaults when running in production."""
        if not self.is_production:
            return
        if self.secret_key == "dev-only-insecure-change-me" or len(self.secret_key) < 32:
            raise ValueError(
                "Production SECRET_KEY must be set to a strong random secret (>= 32 chars)."
            )
        if "local_app_dev_password" in self.database_url or "localhost" in self.database_url:
            raise ValueError("Production DATABASE_URL must not point to local dev defaults.")
        if "sslmode=require" not in self.database_url and "sslmode=verify" not in self.database_url:
            raise ValueError("Production DATABASE_URL must enforce SSL (sslmode=require).")
        if not self.cors_origin_list or "*" in self.cors_origin_list:
            raise ValueError("Production CORS_ORIGINS must explicitly list allowed origins.")
        for origin in self.cors_origin_list:
            if not origin.startswith("https://"):
                raise ValueError(f"Production CORS origin must use HTTPS: {origin}")


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
