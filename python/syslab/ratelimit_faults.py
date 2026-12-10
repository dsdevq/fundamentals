"""Failure-injection variants of the rate limiters. Each one is a single-method bug.

They exist so you can flip a switch and watch a plausible-looking bug hurt (see the tests and
``demos/ratelimit_demo.py``). Do not use them for anything else.

This sits next to ``syslab/ratelimit/`` rather than inside it because that package is a solved
reference solution the agent does not edit; the cache's variants live in ``syslab/cache/faults.py``.
"""

from __future__ import annotations

from syslab.ratelimit import SlidingWindowLimiter


class FixedWindow(SlidingWindowLimiter):
    """Forgets every request at the start of each fixed window, not when it is ``window`` old.

    That is a fixed-window counter: windows are ``[0, window)``, ``[window, 2*window)``, ... It
    looks right inside one window, then ``limit`` requests just before a boundary and ``limit``
    more just after it are all accepted: 2x ``limit`` in far less than one ``window``.
    """

    def _expire(self, now: float) -> None:
        window_start = now - now % self.window
        while self._stamps and self._stamps[0] < window_start:
            self._stamps.popleft()
