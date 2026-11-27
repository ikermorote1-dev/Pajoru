"""Small thread-safe LRU cache for expensive analytics keyed by data snapshot hashes."""

from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Any

from nexus.core.hashing import hash_object


class ResultCache:
    def __init__(self, max_items: int = 256) -> None:
        self.max_items = max_items
        self._data: OrderedDict[str, Any] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    @staticmethod
    def key(namespace: str, **parts: Any) -> str:
        return f"{namespace}:{hash_object(parts)}"

    def get(self, key: str) -> Any | None:
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
                self.hits += 1
                return self._data[key]
            self.misses += 1
            return None

    def put(self, key: str, value: Any) -> None:
        with self._lock:
            self._data[key] = value
            self._data.move_to_end(key)
            while len(self._data) > self.max_items:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {"items": len(self._data), "hits": self.hits, "misses": self.misses}


ANALYTICS_CACHE = ResultCache(512)
