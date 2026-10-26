"""
API key rotation for rate-limit resilience.
Supports comma-separated keys in env vars; rotates on 429 errors.
"""

import os
import random
import threading
from typing import Optional

try:
    from dotenv import load_dotenv

    # Load .env before lazy key rings are created. Existing process
    # environment variables remain authoritative by default.
    load_dotenv()
except Exception:
    # Keep isolated imports/tests working if python-dotenv is unavailable.
    pass


class KeyRing:
    """Round-robin key pool with thread safety.

    Reads the primary env var and, if present, an ``{env_var}_2`` backup
    env var (e.g. ``GEMINI_API_KEY`` + ``GEMINI_API_KEY_2``), merging both
    into the rotation pool. Comma-separated values within each var are also
    supported.
    """

    def __init__(self, env_var: str | tuple[str, ...], default: str = ""):
        env_vars = (env_var,) if isinstance(env_var, str) else env_var
        keys = []
        for env_name in env_vars:
            for var in (env_name, env_name + "_2"):
                raw = os.getenv(var, default if var == env_name else "")
                keys.extend(k.strip() for k in raw.split(",") if k.strip())
        # Filter out empty strings and common .env placeholders so startup
        # diagnostics do not report an unconfigured provider as available.
        placeholder_markers = (
            "your_",
            "your-",
            "placeholder",
            "replace_me",
            "replace-this",
            "change_me",
            "<your",
        )
        filtered_keys = [
            key
            for key in keys
            if key
            and key != default
            and not any(marker in key.lower() for marker in placeholder_markers)
        ]
        # Avoid sending the same credential twice when both aliases are set.
        keys = list(dict.fromkeys(filtered_keys))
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
_OPENROUTER_KEYS: Optional[KeyRing] = None
_GROQ_KEYS: Optional[KeyRing] = None


def gemini_keys() -> KeyRing:
    global _GEMINI_KEYS
    if _GEMINI_KEYS is None:
        # Google documents both names; accept either without requiring users
        # to rename an existing GEMINI_API_KEY.
        _GEMINI_KEYS = KeyRing(("GEMINI_API_KEY", "GOOGLE_API_KEY"))
    return _GEMINI_KEYS


def openrouter_keys() -> KeyRing:
    global _OPENROUTER_KEYS
    if _OPENROUTER_KEYS is None:
        _OPENROUTER_KEYS = KeyRing("OPENROUTER_API_KEY")
    return _OPENROUTER_KEYS


def groq_keys() -> KeyRing:
    global _GROQ_KEYS
    if _GROQ_KEYS is None:
        _GROQ_KEYS = KeyRing("GROQ_API_KEY")
    return _GROQ_KEYS


def provider_key_status() -> dict[str, dict[str, int | bool]]:
    """Return non-sensitive provider key availability for diagnostics."""
    rings = {
        "openrouter": openrouter_keys(),
        "gemini": gemini_keys(),
        "groq": groq_keys(),
    }
    return {
        name: {"configured": ring.has_keys, "count": ring.count}
        for name, ring in rings.items()
    }
