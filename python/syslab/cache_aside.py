"""Cache-aside with delete-on-write: the cache's write path, over a versioned backing store.

``LRUCache.get_or_load`` is the read half. This module adds the half that changes data: a
``BackingStore`` (the source of truth, a dict with a version per key) and ``CacheAside``, which
reads through an ``LRUCache`` and, on a write, updates the store and then deletes the key from the
cache (invalidation), so the next read misses and loads the new value.

It sits next to ``syslab/cache/`` rather than in it and uses ``LRUCache`` unchanged. A read is three
steps, ``lookup``, ``load`` and ``fill``, so a test or a demo can stop a reader between any two and
run a write in the gap: that gap is the stale fill.

The mitigation is a versioned fill, chosen over a lease and a delayed second delete: it uses the
version the store already keeps, refuses exactly the stale fills whatever the timing, and needs no
extra round trip. A lease (the cache hands a token to the first miss and a delete voids it) works
too but needs cache-server support; a delayed second delete works only when the reader is faster
than the delay, which is a timing guess.
"""

from __future__ import annotations

import threading
from collections.abc import Hashable
from typing import Any, cast

from syslab.cache import LRUCache
from syslab.clock import Clock, monotonic

_MISSING: Any = object()


class BackingStore[K: Hashable, V]:
    """The source of truth: a dict with a version per key. Each write bumps its key's version.

    The first write of a key is version 1. ``reads`` and ``writes`` count calls, so a test can see
    how much traffic got past the cache.
    """

    def __init__(self) -> None:
        self._data: dict[K, tuple[V, int]] = {}
        self._lock = threading.Lock()
        self.reads = self.writes = 0

    def read(self, key: K) -> tuple[V, int] | None:
        """The value and its version, or ``None`` if the key was never written."""
        with self._lock:
            self.reads += 1
            return self._data.get(key)

    def write(self, key: K, value: V) -> int:
        """Store ``value`` and return its new version."""
        with self._lock:
            self.writes += 1
            _, version = self._data.get(key, (None, 0))
            self._data[key] = (value, version + 1)
            return version + 1


class CacheAside[K: Hashable, V]:
    """Cache-aside over ``store``: reads fill the cache on a miss, writes delete the cached key.

    ``versioned_fill=True`` (the default) is the stale-fill mitigation: the cache side remembers the
    newest version it has seen for each key, from writes and from fills, and refuses a fill whose
    version is older. With ``False`` every fill lands, so a reader that loaded before a write and
    fills after its invalidation puts the old value back until the TTL runs out.

    Values must not be ``None``: ``lookup`` and ``read`` use it for a miss.
    """

    def __init__(
        self,
        store: BackingStore[K, V],
        capacity: int,
        ttl: float | None = None,
        clock: Clock = monotonic,
        versioned_fill: bool = True,
    ) -> None:
        self.store = store
        self.cache = LRUCache[K, V](capacity, ttl=ttl, clock=clock)
        self.versioned_fill = versioned_fill
        # key -> newest version this side has seen; one int per key ever written or filled.
        self._newest: dict[K, int] = {}
        self._lock = threading.Lock()
        self.refused_fills = 0

    def read(self, key: K) -> V | None:
        """``lookup``, then on a miss ``load`` and ``fill``. ``None`` if the store lacks the key."""
        cached = self.lookup(key)
        if cached is not None:
            return cached
        loaded = self.load(key)
        if loaded is None:
            return None
        value, version = loaded
        self.fill(key, value, version)
        return value

    def lookup(self, key: K) -> V | None:
        """Step 1 of a read: the cached value, or ``None`` on a miss."""
        cached = self.cache.get(key, _MISSING)
        return None if cached is _MISSING else cast(V, cached)

    def load(self, key: K) -> tuple[V, int] | None:
        """Step 2 of a read, after a miss: the value and version from the store."""
        return self.store.read(key)

    def fill(self, key: K, value: V, version: int) -> bool:
        """Step 3 of a read: put what ``load`` returned into the cache. ``False`` if refused."""
        with self._lock:
            if self.versioned_fill:
                if version < self._newest.get(key, 0):
                    self.refused_fills += 1
                    return False
                self._newest[key] = version
            self.cache.put(key, value)
            return True

    def write(self, key: K, value: V) -> int:
        """Update the store, then invalidate: delete the key from the cache. Returns the version."""
        version = self.store.write(key, value)
        with self._lock:
            if self.versioned_fill:
                self._newest[key] = max(version, self._newest.get(key, 0))
            self.cache.delete(key)
        return version
