"""
API key rotation for rate-limit resilience.
Supports comma-separated keys in env vars; rotates on 429 errors.
"""

import os
import random
import threading
from typing import Optional


class KeyRing:
    """Round-robin key pool with thread safety."""

    def __init__(self, env_var: str, default: str = ""):
        raw = os.getenv(env_var, default)
        keys = [k.strip() for k in raw.split(",") if k.strip()]
        # Shuffle so different processes don't all start on key 0
        random.shuffle(keys)
        self._keys = keys
        self._lock = threading.Lock()
        self._index = 0

    @property
    def has_keys(self) -> bool:
        return len(self._keys) > 0

    @property
    def count(self) -> int:
        return len(self._keys)

    def current(self) -> Optional[str]:
        if not self._keys:
            return None
        with self._lock:
            return self._keys[self._index % len(self._keys)]

    def rotate(self) -> Optional[str]:
        if not self._keys:
            return None
        with self._lock:
            self._index = (self._index + 1) % len(self._keys)
            return self._keys[self._index]

    def is_ratelimit_error(self, error: Exception) -> bool:
        msg = str(error).lower()
        return any(k in msg for k in ("429", "rate_limit", "quota", "resource exhausted", "too many requests"))


# Shared instances (lazy init)
_GEMINI_KEYS: Optional[KeyRing] = None
_GROQ_KEYS: Optional[KeyRing] = None


def gemini_keys() -> KeyRing:
    global _GEMINI_KEYS
    if _GEMINI_KEYS is None:
        _GEMINI_KEYS = KeyRing("GEMINI_API_KEY")
    return _GEMINI_KEYS


def groq_keys() -> KeyRing:
    global _GROQ_KEYS
    if _GROQ_KEYS is None:
        _GROQ_KEYS = KeyRing("GROQ_API_KEY")
    return _GROQ_KEYS
