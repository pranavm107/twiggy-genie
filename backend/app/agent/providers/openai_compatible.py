from __future__ import annotations

import asyncio
import json
import logging
import time
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from app.agent.providers.base import (
    LLMMessage,
    LLMResponse,
    LLMToolCall,
    ProviderAuthenticationError,
    ProviderMalformedResponseError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)

logger = logging.getLogger("twiggy.llm_provider")


class OpenAICompatibleProvider:
    """OpenAI-compatible chat completions provider using httpx with timeouts and retries."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float = 30.0,
        max_retries: int = 1,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(0, max_retries)

    async def generate_turn(
        self,
        *,
        messages: list[LLMMessage],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        if not self.base_url or not self.api_key or not self.model:
            raise ProviderUnavailableError("LLM provider is not configured.")

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [_serialize_message(m) for m in messages],
            "temperature": 0.2,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        timeout = httpx.Timeout(
            connect=min(5.0, self.timeout_seconds),
            read=self.timeout_seconds,
            write=10.0,
            pool=5.0,
        )
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            t0 = time.perf_counter()
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    resp = await client.post(
                        f"{self.base_url}/chat/completions",
                        headers=headers,
                        json=payload,
                    )
                latency_ms = round((time.perf_counter() - t0) * 1000, 2)
                if resp.status_code == 429:
                    retry_after = _parse_retry_after(resp.headers.get("Retry-After"))
                    raise ProviderRateLimitError(
                        "Provider returned HTTP 429.",
                        retry_after_seconds=retry_after,
                    )
                if resp.status_code >= 500:
                    last_exc = ProviderUnavailableError(
                        f"Provider returned HTTP {resp.status_code}."
                    )
                    if attempt < self.max_retries:
                        await asyncio.sleep(0.25 * (attempt + 1))
                    continue
                if resp.status_code in (401, 403):
                    raise ProviderAuthenticationError(
                        f"Provider rejected authentication ({resp.status_code})."
                    )
                if resp.status_code >= 400:
                    raise ProviderUnavailableError(
                        f"Provider rejected request ({resp.status_code})."
                    )
                parsed = _parse_response(resp.json(), latency_ms=latency_ms)
                logger.info(
                    "LLM turn completed model=%s latency_ms=%.2f tool_calls=%d usage=%s",
                    self.model,
                    latency_ms,
                    len(parsed.tool_calls),
                    parsed.usage,
                )
                return parsed
            except httpx.TimeoutException as exc:
                last_exc = ProviderTimeoutError("LLM provider request timed out.")
                last_exc.__cause__ = exc
                if attempt < self.max_retries:
                    await asyncio.sleep(0.25 * (attempt + 1))
            except httpx.HTTPError as exc:
                last_exc = ProviderUnavailableError("LLM provider network error.")
                last_exc.__cause__ = exc
                if attempt < self.max_retries:
                    await asyncio.sleep(0.25 * (attempt + 1))

        assert last_exc is not None
        raise last_exc


def _parse_retry_after(header_val: str | None) -> float | None:
    """Parse HTTP Retry-After header (seconds or HTTP-date), clamped to [0, 3600]."""
    if not header_val:
        return None
    raw = header_val.strip()
    try:
        secs = float(raw)
        return max(0.0, min(3600.0, secs))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        delta = dt.timestamp() - time.time()
        return max(0.0, min(3600.0, delta))
    except (TypeError, ValueError):
        return None


def _serialize_message(msg: LLMMessage) -> dict[str, Any]:
    content_val: str | None = msg.content
    if msg.role == "assistant" and msg.tool_calls and not msg.content:
        content_val = None
    out: dict[str, Any] = {"role": msg.role, "content": content_val}
    if msg.tool_call_id:
        out["tool_call_id"] = msg.tool_call_id
    if msg.role == "tool" and msg.tool_name:
        out["name"] = msg.tool_name
    if msg.tool_calls:
        serialized_calls: list[dict[str, Any]] = []
        for tc in msg.tool_calls:
            call_obj: dict[str, Any] = {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.name,
                    "arguments": json.dumps(tc.arguments),
                },
            }
            if tc.extra_content is not None:
                call_obj["extra_content"] = tc.extra_content
            serialized_calls.append(call_obj)
        out["tool_calls"] = serialized_calls
    return out


def _parse_response(raw: Any, *, latency_ms: float | None = None) -> LLMResponse:
    try:
        choices = raw["choices"]
        message = choices[0]["message"]
        finish_reason = str(choices[0].get("finish_reason") or "stop")
        content = str(message.get("content") or "")
        raw_calls = message.get("tool_calls") or []
        parsed_calls: list[LLMToolCall] = []
        for tc in raw_calls:
            fn = tc["function"]
            raw_args = fn.get("arguments") or "{}"
            args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            if not isinstance(args, dict):
                raise ValueError("Tool arguments must be a JSON object.")
            extra = tc.get("extra_content")
            parsed_calls.append(
                LLMToolCall(
                    id=str(tc.get("id") or "call_0"),
                    name=str(fn["name"]),
                    arguments=args,
                    extra_content=extra if isinstance(extra, dict) else None,
                )
            )
        raw_usage = raw.get("usage")
        usage: dict[str, int] | None = None
        if isinstance(raw_usage, dict):
            usage = {
                k: int(raw_usage[k])
                for k in ("prompt_tokens", "completion_tokens", "total_tokens")
                if isinstance(raw_usage.get(k), (int, float))
            }
        return LLMResponse(
            content=content,
            tool_calls=parsed_calls,
            finish_reason=finish_reason,
            usage=usage,
            latency_ms=latency_ms,
        )
    except Exception as exc:
        raise ProviderMalformedResponseError("Malformed response from LLM provider.") from exc
