from __future__ import annotations

import logging
from functools import lru_cache

from app.agent.providers.base import LLMProvider
from app.agent.providers.openai_compatible import OpenAICompatibleProvider
from app.agent.providers.router import (
    DEFAULT_OLLAMA_BASE_URL,
    GEMINI_OPENAI_BASE_URL,
    GROQ_OPENAI_BASE_URL,
    OPENROUTER_OPENAI_BASE_URL,
    PaidProviderBlockedError,
    ProviderSlot,
    ZeroCostProviderRouter,
    validate_zero_cost_target,
)
from app.core.config import Settings, get_settings

logger = logging.getLogger("twiggy.llm_factory")


@lru_cache(maxsize=8)
def _cached_router(
    gemini_key: str,
    gemini_model: str,
    gemini_budget: int,
    groq_key: str,
    groq_model: str,
    groq_budget: int,
    openrouter_key: str,
    openrouter_model: str,
    openrouter_budget: int,
    ollama_url: str,
    ollama_model: str,
    is_production: bool,
    timeout_seconds: float,
    max_retries: int,
    cooldown_seconds: float,
    auth_cooldown_seconds: float,
    allow_paid: bool,
) -> ZeroCostProviderRouter | None:
    slots: list[ProviderSlot] = []

    if gemini_key and gemini_model:
        slots.append(
            ProviderSlot(
                name="gemini",
                base_url=GEMINI_OPENAI_BASE_URL,
                model=gemini_model,
                daily_budget=gemini_budget,
                provider=OpenAICompatibleProvider(
                    base_url=GEMINI_OPENAI_BASE_URL,
                    api_key=gemini_key,
                    model=gemini_model,
                    timeout_seconds=timeout_seconds,
                    max_retries=max_retries,
                ),
            )
        )

    if groq_key and groq_model:
        slots.append(
            ProviderSlot(
                name="groq",
                base_url=GROQ_OPENAI_BASE_URL,
                model=groq_model,
                daily_budget=groq_budget,
                provider=OpenAICompatibleProvider(
                    base_url=GROQ_OPENAI_BASE_URL,
                    api_key=groq_key,
                    model=groq_model,
                    timeout_seconds=timeout_seconds,
                    max_retries=max_retries,
                ),
            )
        )

    if openrouter_key and openrouter_model:
        try:
            validate_zero_cost_target(
                name="openrouter",
                base_url=OPENROUTER_OPENAI_BASE_URL,
                model=openrouter_model,
                allow_paid=allow_paid,
            )
            slots.append(
                ProviderSlot(
                    name="openrouter",
                    base_url=OPENROUTER_OPENAI_BASE_URL,
                    model=openrouter_model,
                    daily_budget=openrouter_budget,
                    provider=OpenAICompatibleProvider(
                        base_url=OPENROUTER_OPENAI_BASE_URL,
                        api_key=openrouter_key,
                        model=openrouter_model,
                        timeout_seconds=timeout_seconds,
                        max_retries=max_retries,
                    ),
                )
            )
        except PaidProviderBlockedError as exc:
            logger.warning("Skipping OpenRouter slot: %s", exc)

    if not is_production and ollama_model:
        eff_ollama_url = ollama_url or DEFAULT_OLLAMA_BASE_URL
        try:
            validate_zero_cost_target(
                name="ollama",
                base_url=eff_ollama_url,
                model=ollama_model,
                allow_paid=allow_paid,
            )
            slots.append(
                ProviderSlot(
                    name="ollama",
                    base_url=eff_ollama_url,
                    model=ollama_model,
                    daily_budget=0,
                    is_local=True,
                    provider=OpenAICompatibleProvider(
                        base_url=eff_ollama_url,
                        api_key="ollama",
                        model=ollama_model,
                        timeout_seconds=timeout_seconds,
                        max_retries=0,
                    ),
                )
            )
        except PaidProviderBlockedError as exc:
            logger.warning("Skipping Ollama slot: %s", exc)

    if not slots:
        return None
    return ZeroCostProviderRouter(
        slots=slots,
        cooldown_seconds=cooldown_seconds,
        auth_cooldown_seconds=auth_cooldown_seconds,
        allow_paid=allow_paid,
    )


def get_zero_cost_provider_router(
    settings: Settings | None = None,
) -> ZeroCostProviderRouter | None:
    """Build or return cached zero-cost router: Gemini -> Groq -> OpenRouter :free -> Ollama."""
    cfg = settings or get_settings()
    return _cached_router(
        cfg.gemini_api_key.strip(),
        cfg.gemini_model.strip(),
        cfg.gemini_daily_budget,
        cfg.groq_api_key.strip(),
        cfg.groq_model.strip(),
        cfg.groq_daily_budget,
        cfg.openrouter_api_key.strip(),
        cfg.openrouter_model.strip(),
        cfg.openrouter_daily_budget,
        cfg.ollama_base_url.strip(),
        cfg.ollama_model.strip(),
        cfg.is_production,
        cfg.llm_timeout_seconds,
        cfg.llm_max_retries,
        cfg.llm_cooldown_seconds,
        cfg.llm_auth_cooldown_seconds,
        cfg.llm_allow_paid,
    )


def get_llm_provider(settings: Settings | None = None) -> LLMProvider | None:
    """Return zero-cost multi-provider router if configured, else legacy provider or None."""
    cfg = settings or get_settings()
    router = get_zero_cost_provider_router(cfg)
    if router is not None:
        return router

    base_url = cfg.llm_base_url.strip()
    api_key = cfg.llm_api_key.strip()
    model = cfg.llm_model.strip()
    if not base_url or not api_key or not model:
        return None
    return OpenAICompatibleProvider(
        base_url=base_url,
        api_key=api_key,
        model=model,
        timeout_seconds=cfg.llm_timeout_seconds,
        max_retries=cfg.llm_max_retries,
    )
