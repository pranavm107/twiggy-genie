from __future__ import annotations

from app.agent.providers.base import LLMProvider
from app.agent.providers.openai_compatible import OpenAICompatibleProvider
from app.core.config import Settings, get_settings


def get_llm_provider(settings: Settings | None = None) -> LLMProvider | None:
    """Return configured LLM provider, or None when credentials/model are absent."""
    cfg = settings or get_settings()
    if not cfg.llm_base_url or not cfg.llm_api_key or not cfg.llm_model:
        return None
    return OpenAICompatibleProvider(
        base_url=cfg.llm_base_url,
        api_key=cfg.llm_api_key,
        model=cfg.llm_model,
        timeout_seconds=cfg.llm_timeout_seconds,
        max_retries=cfg.llm_max_retries,
    )
