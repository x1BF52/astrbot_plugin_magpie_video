"""Bounded LRU + TTL in-memory cache for recent conversation images."""

from __future__ import annotations

import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass

DEFAULT_TTL_SECONDS = 30 * 60
DEFAULT_MAX_SESSIONS = 32
DEFAULT_MAX_BYTES = 48 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class _CacheEntry:
    expires_at: float
    images: tuple[str, ...]
    size_bytes: int


class RecentContextImageCache:
    """Keep the latest directly-sent images per (session, sender) with strict bounds."""

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        max_sessions: int = DEFAULT_MAX_SESSIONS,
        max_bytes: int = DEFAULT_MAX_BYTES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl_seconds = max(0.0, ttl_seconds)
        self._max_sessions = max(0, max_sessions)
        self._max_bytes = max(0, max_bytes)
        self._clock = clock
        self._entries: OrderedDict[str, _CacheEntry] = OrderedDict()
        self._size_bytes = 0

    def put(self, key: str, image_data_urls: Iterable[str]) -> None:
        """Store or replace cached image data URLs for a session/sender key."""
        clean_key = key.strip()
        items = tuple(s.strip() for s in image_data_urls if isinstance(s, str) and s.strip())
        size_bytes = sum(len(item.encode("utf-8")) for item in items)

        self._remove(clean_key)
        self._prune_expired()

        if (
            not clean_key
            or not items
            or self._ttl_seconds <= 0
            or self._max_sessions <= 0
            or size_bytes > self._max_bytes
        ):
            return

        self._entries[clean_key] = _CacheEntry(
            expires_at=self._clock() + self._ttl_seconds,
            images=items,
            size_bytes=size_bytes,
        )
        self._size_bytes += size_bytes

        while (
            len(self._entries) > self._max_sessions
            or self._size_bytes > self._max_bytes
        ):
            oldest_key = next(iter(self._entries))
            self._remove(oldest_key)

    def get(self, key: str) -> list[str]:
        """Return cached image data URLs and bump LRU recency."""
        self._prune_expired()
        clean_key = key.strip()
        entry = self._entries.get(clean_key)
        if not entry:
            return []
        self._entries.move_to_end(clean_key)
        return list(entry.images)

    def clear(self) -> None:
        self._entries.clear()
        self._size_bytes = 0

    def _remove(self, key: str) -> None:
        entry = self._entries.pop(key, None)
        if entry:
            self._size_bytes -= entry.size_bytes

    def _prune_expired(self) -> None:
        now = self._clock()
        expired = [k for k, entry in self._entries.items() if entry.expires_at <= now]
        for k in expired:
            self._remove(k)
