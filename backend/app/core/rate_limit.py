from __future__ import annotations

import ipaddress
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, status

from app.core.config import Settings, get_settings


def _is_trusted_proxy(
    ip_str: str,
    trusted_networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    if not ip_str or not trusted_networks:
        return False
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return any(addr in net for net in trusted_networks)


def extract_client_ip(request: Request, settings: Settings | None = None) -> str:
    """Resolve client IP safely without trusting spoofed X-Forwarded-For headers.

    Only inspects X-Forwarded-For when the immediate TCP peer is in TRUSTED_PROXIES,
    and walks right-to-left to pick the first untrusted hop.
    """
    cfg = settings or get_settings()
    peer_ip = request.client.host if request.client and request.client.host else ""
    trusted_networks = cfg.trusted_proxy_networks

    if not _is_trusted_proxy(peer_ip, trusted_networks):
        return peer_ip or "unknown"

    forwarded_for = request.headers.get("x-forwarded-for")
    if not forwarded_for:
        return peer_ip

    hops = [part.strip() for part in forwarded_for.split(",") if part.strip()]
    for hop in reversed(hops):
        try:
            addr = ipaddress.ip_address(hop)
        except ValueError:
            return peer_ip
        if not any(addr in net for net in trusted_networks):
            return str(addr)

    return peer_ip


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


def require_rate_limit(
    scope: str,
    *,
    max_requests_attr: str = "auth_rate_limit_max_requests",
    window_seconds_attr: str = "auth_rate_limit_window_seconds",
):
    """FastAPI dependency enforcing per-IP sliding-window rate limiting."""

    def _dependency(request: Request) -> None:
        settings = get_settings()
        client_host = extract_client_ip(request, settings)
        key = f"{scope}:{client_host}"
        max_requests = int(getattr(settings, max_requests_attr))
        window_seconds = int(getattr(settings, window_seconds_attr))
        retry_after = rate_limiter.check(
            key,
            max_requests=max_requests,
            window_seconds=window_seconds,
        )
        if retry_after is not None:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )

    return _dependency
