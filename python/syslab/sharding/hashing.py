"""Hash functions for the ring: a key or a virtual node name in, a point on the ring out.

Python's built-in ``hash`` is salted per process for strings, so two processes would build
different rings; these are stable across runs and machines.
"""

from __future__ import annotations

import hashlib
import zlib
from collections.abc import Callable

type Hash = Callable[[str], int]


def md5_hash(text: str) -> int:
    """First 8 bytes of MD5 as an integer: well mixed, 64 bits, so ring points almost never tie."""
    return int.from_bytes(hashlib.md5(text.encode(), usedforsecurity=False).digest()[:8], "big")


def crc32_hash(text: str) -> int:
    """CRC-32: cheap and 32 bits, but its low bits mix poorly on keys that differ in one digit."""
    return zlib.crc32(text.encode())
