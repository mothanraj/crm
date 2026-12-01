from __future__ import annotations

import random
import threading
import time
from typing import Any, Hashable

# Registered caches can be invalidated together after a write.
_REGISTRY: list["TTLCache"] = []
_REGISTRY_LOCK = threading.Lock()


def register(cache: "TTLCache") -> "TTLCache":
    with _REGISTRY_LOCK:
        _REGISTRY.append(cache)
    return cache


def invalidate_all() -> None:
    with _REGISTRY_LOCK:
        caches = list(_REGISTRY)
    for cache in caches:
        cache.clear()


class TTLCache:
    def __init__(self, ttl_seconds: float, maxsize: int = 512, jitter: float = 0.1):
        self.ttl_seconds = ttl_seconds
        self.maxsize = maxsize
        # Randomise expiries so caches created together don't expire together.
        self.jitter = max(0.0, min(1.0, jitter))
        self._lock = threading.Lock()
        self._data: dict[Hashable, tuple[float, Any]] = {}

    def _expiry(self, now: float) -> float:
        factor = 1.0 + random.uniform(-self.jitter, self.jitter)
        return now + self.ttl_seconds * factor

    def get(self, key: Hashable) -> Any | None:
        now = time.monotonic()
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if expires_at <= now:
                self._data.pop(key, None)
                return None
            return value

    def set(self, key: Hashable, value: Any) -> None:
        now = time.monotonic()
        with self._lock:
            if len(self._data) >= self.maxsize:
                expired = [k for k, (expires_at, _) in self._data.items() if expires_at <= now]
                for k in expired:
                    self._data.pop(k, None)
                while len(self._data) >= self.maxsize:
                    self._data.pop(next(iter(self._data)))
            self._data[key] = (self._expiry(now), value)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
