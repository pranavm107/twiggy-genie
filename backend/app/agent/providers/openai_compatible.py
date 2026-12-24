from __future__ import annotations

import json
from typing import Any

import httpx

from app.agent.providers.base import (
    LLMMessage,
    LLMResponse,
    LLMToolCall,
    ProviderMalformedResponseError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)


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

        last_exc: Exception | None = None
        for _attempt in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    resp = await client.post(
                        f"{self.base_url}/chat/completions",
                        headers=headers,
                        json=payload,
                    )
                if resp.status_code >= 500 or resp.status_code == 429:
                    last_exc = ProviderUnavailableError(
                        f"Provider returned HTTP {resp.status_code}."
                    )
                    continue
                if resp.status_code >= 400:
                    raise ProviderUnavailableError(
                        f"Provider rejected request ({resp.status_code})."
                    )
                return _parse_response(resp.json())
            except httpx.TimeoutException as exc:
                last_exc = ProviderTimeoutError("LLM provider request timed out.")
                last_exc.__cause__ = exc
            except httpx.HTTPError as exc:
                last_exc = ProviderUnavailableError("LLM provider network error.")
                last_exc.__cause__ = exc

        assert last_exc is not None
        raise last_exc


def _serialize_message(msg: LLMMessage) -> dict[str, Any]:
    out: dict[str, Any] = {"role": msg.role, "content": msg.content}
    if msg.tool_call_id:
        out["tool_call_id"] = msg.tool_call_id
    if msg.tool_calls:
        out["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.name,
                    "arguments": json.dumps(tc.arguments),
                },
            }
            for tc in msg.tool_calls
        ]
    return out


def _parse_response(raw: Any) -> LLMResponse:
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
            parsed_calls.append(
                LLMToolCall(
                    id=str(tc.get("id") or "call_0"),
                    name=str(fn["name"]),
                    arguments=args,
                )
            )
        return LLMResponse(content=content, tool_calls=parsed_calls, finish_reason=finish_reason)
    except Exception as exc:
        raise ProviderMalformedResponseError("Malformed response from LLM provider.") from exc
