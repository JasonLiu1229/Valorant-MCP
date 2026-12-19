"""A small in-memory cache with a time-to-live per entry and a size cap.

Claude often calls the same tool several times in one conversation, so caching
keeps answers fast and keeps us far below PandaScore's free rate limit
(1000 requests/hour).
"""

import time
from collections import OrderedDict
from typing import Any


class TTLCache:
    def __init__(self, max_entries: int = 512) -> None:
        self._store: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._max_entries = max_entries

    def get(self, key: str) -> Any | None:
        entry = self._store.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if time.monotonic() >= expires_at:
            del self._store[key]
            return None
        self._store.move_to_end(key)  # mark as recently used
        return value

    def set(self, key: str, value: Any, ttl_s: float) -> None:
        self._store[key] = (time.monotonic() + ttl_s, value)
        self._store.move_to_end(key)
        while len(self._store) > self._max_entries:
            self._store.popitem(last=False)  # evict least recently used

    def clear(self) -> None:
        self._store.clear()

    def __len__(self) -> int:
        return len(self._store)
