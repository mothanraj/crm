"""Lightweight HTTP hardening middleware.

No new dependencies are introduced. Two concerns are handled here:

* ``RequestContextMiddleware`` attaches a request ID and a small set of
  security headers to every response.
* ``RateLimitMiddleware`` applies *per-endpoint-class* sliding-window limits,
  keyed by client IP. This is an in-process limiter: it protects a single
  instance. A shared store (e.g. Redis) is required before scaling to multiple
  instances; see REMAINING_ISSUES.md.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass

from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse

from app.core.config import settings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Limit:
    max_requests: int
    window: float


def _limit(name: str, default: int, window: float = 60.0) -> Limit:
    """Read an operator-overridable limit from settings when it exists."""
    value = getattr(settings, name, default)
    try:
        value = int(value)
    except (TypeError, ValueError):
        value = default
    return Limit(max(1, value), window)


# Sensitive or expensive endpoints get tighter budgets than ordinary reads.
DEFAULT_LIMIT = Limit(600, 60.0)
RULES: tuple[tuple[str, Limit], ...] = (
    ("/api/auth/login", _limit("RATE_LIMIT_LOGIN_PER_MINUTE", 10)),
    ("/api/auth/refresh", _limit("RATE_LIMIT_REFRESH_PER_MINUTE", 30)),
    ("/api/import/excel", Limit(10, 3600.0)),
    ("/api/admin/email/test", Limit(10, 3600.0)),
    ("/api/admin/overdue-digest/run", Limit(10, 3600.0)),
    ("/api/employees/", Limit(60, 3600.0)),
)


def _client_ip(scope: dict) -> str:
    """Use the first forwarded hop when behind Render's reverse proxy."""
    headers = dict(scope.get("headers") or ())
    forwarded = headers.get(b"x-forwarded-for")
    if forwarded:
        first = forwarded.decode("latin-1").split(",")[0].strip()
        if first:
            return first
    client = scope.get("client")
    return str(client[0]) if client else "unknown"


class _WindowLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()
        self._calls = 0

    def check(self, key: str, limit: Limit) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - limit.window
        with self._lock:
            # Bound memory if clients rotate IPs or paths.
            if len(self._hits) > 20000:
                self._hits.clear()
            hits = self._hits[key]
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= limit.max_requests:
                retry = max(1, int(hits[0] + limit.window - now) + 1)
                return False, retry
            hits.append(now)
            self._calls += 1
            if self._calls % 1000 == 0:
                for stale in [k for k, v in self._hits.items() if not v]:
                    del self._hits[stale]
            return True, 0


class RateLimitMiddleware:
    """Sliding-window limiter. Applies only to /api/* routes."""

    def __init__(self, app):
        self.app = app
        self.limiter = _WindowLimiter()

    @staticmethod
    def _rule_for(path: str) -> Limit:
        for prefix, limit in RULES:
            if path == prefix.rstrip("/") or path.startswith(prefix):
                return limit
        return DEFAULT_LIMIT

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope.get("path", "").startswith("/api/"):
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        ok, retry_after = self.limiter.check(f"{_client_ip(scope)}|{path}", self._rule_for(path))
        if not ok:
            response = JSONResponse(
                {"detail": "Too many requests — please retry shortly", "retry_after": retry_after},
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


class RequestContextMiddleware:
    """Attach a request ID and baseline security headers to every response."""

    HEADERS = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
    }

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        headers = dict(scope.get("headers") or ())
        proto = headers.get(b"x-forwarded-proto", b"").decode("latin-1").split(",")[0].strip()
        secure = scope.get("scheme") == "https" or proto == "https"

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                mutable = MutableHeaders(scope=message)
                mutable["X-Request-ID"] = request_id
                for name, value in self.HEADERS.items():
                    mutable.setdefault(name, value)
                if secure:
                    mutable.setdefault(
                        "Strict-Transport-Security",
                        "max-age=31536000; includeSubDomains",
                    )
            await send(message)

        await self.app(scope, receive, send_with_headers)
