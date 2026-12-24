from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, status

from app.core.config import get_settings


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter for single-instance protection."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, max_requests: int, window_seconds: int) -> int | None:
        """Record a hit and return retry_after_seconds if limit exceeded, else None."""
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._buckets[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= max_requests:
                retry_after = max(1, int(bucket[0] + window_seconds - now) + 1)
                return retry_after
            bucket.append(now)
            return None

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


rate_limiter = SlidingWindowRateLimiter()


def require_rate_limit(scope: str):
    """FastAPI dependency enforcing per-IP sliding-window rate limiting."""

    def _dependency(request: Request) -> None:
        settings = get_settings()
        client_host = request.client.host if request.client else "unknown"
        key = f"{scope}:{client_host}"
        retry_after = rate_limiter.check(
            key,
            max_requests=settings.auth_rate_limit_max_requests,
            window_seconds=settings.auth_rate_limit_window_seconds,
        )
        if retry_after is not None:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )

    return _dependency

