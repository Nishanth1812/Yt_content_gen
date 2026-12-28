"""Canonical cache key helpers shared by pipeline stages."""

import hashlib
import json
from typing import Any


def cache_key(**inputs: Any) -> str:
    """Return a stable SHA-256 identity for a set of cache inputs."""
    payload = json.dumps(
        {"cache_schema_version": 1, **inputs},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
