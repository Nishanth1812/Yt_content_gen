"""Structured JSONL traces with pattern-based secret redaction.

Tracing is local-only. It never reads environment values, token files or
private analytics; redaction masks token-shaped strings and drops keys whose
names declare credentials.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SECRET_KEY_RE = re.compile(
    r"(api[_-]?key|access[_-]?token|token|secret|password|credential|authorization)",
    re.IGNORECASE,
)
SECRET_VALUE_PATTERNS = (
    # Provider key shapes, including prefixed keys such as Groq's ``gsk_`` and
    # OpenRouter's ``sk-or-v1-``.
    re.compile(
        r"\b(?:github_pat|sk-or-v1|gsk|ghp|gho|ghu|ghs|sk|rk)[_-][A-Za-z0-9._-]{8,}\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bBearer\s+[A-Za-z0-9._-]{8,}\b", re.IGNORECASE),
    # ``KEY=value`` pairs. The lookbehind replaces the old ``\b``: ``_`` is a word
    # character, so ``\b`` never matched the credential part of a suffixed name
    # such as ``OPENROUTER_API_KEY=...`` or ``FLASK_SECRET_KEY=...``.
    re.compile(
        r"(?<![A-Za-z0-9])(?:api[_-]?key|access[_-]?token|token|secret|password|credential|authorization)"
        r"(?:[_-](?:key|token|id|value))?\s*[=:]\s*[A-Za-z0-9._\-/+]{6,}",
        re.IGNORECASE,
    ),
)
REDACTED = "[REDACTED]"


def _redact_text(value: str) -> str:
    for pattern in SECRET_VALUE_PATTERNS:
        value = pattern.sub(REDACTED, value)
    return value


def redact(value: Any, _depth: int = 0) -> Any:
    """Recursively drop secret-named fields and mask token-shaped strings."""
    if _depth > 12:
        return REDACTED
    if isinstance(value, dict):
        return {
            key: redact(item, _depth + 1)
            for key, item in value.items()
            if not SECRET_KEY_RE.search(str(key))
        }
    if isinstance(value, (list, tuple)):
        return [redact(item, _depth + 1) for item in value]
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _redact_text(str(value))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class TraceRecorder:
    """Append structured, redacted records to a local JSONL file."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, event: dict[str, Any]) -> None:
        row = redact(dict(event))
        row.setdefault("timestamp", _utc_now())
        line = json.dumps(row, sort_keys=True, ensure_ascii=False, default=str)
        with self.path.open("a", encoding="utf-8") as output:
            output.write(line + "\n")
