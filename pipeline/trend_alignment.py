"""Small, deterministic helpers for enforcing a selected trend subject."""

from __future__ import annotations

import math
import re
from typing import Any


_STOP_WORDS = {
    "a", "an", "and", "about", "at", "by", "for", "from", "in", "into",
    "is", "it", "of", "on", "or", "the", "this", "to", "was", "with",
}


def _normalize(value: Any) -> str:
    return " ".join(str(value or "").lower().split()).strip()


def trend_tokens(required_trend: str) -> list[str]:
    normalized = _normalize(required_trend)
    return [
        token
        for token in re.findall(r"[a-z0-9]+", normalized)
        if token not in _STOP_WORDS and len(token) > 1
    ]


def story_trend_text(story: Any) -> str:
    blueprint = getattr(story, "blueprint", None)
    values = [
        getattr(story, "concept", ""),
        getattr(story, "hook_line", ""),
        getattr(story, "voice_script", ""),
    ]
    if blueprint:
        values.extend(text for _, text in blueprint.to_stage_list())
    return _normalize(" ".join(str(value or "") for value in values))


def trend_alignment_score(story: Any, required_trend: str | None) -> float:
    """Return 0..1 alignment, with exact phrase matches receiving full credit."""
    normalized_trend = _normalize(required_trend)
    if not normalized_trend:
        return 1.0

    content = story_trend_text(story)
    if normalized_trend in content:
        return 1.0

    tokens = trend_tokens(normalized_trend)
    if not tokens:
        return 0.0
    hits = sum(1 for token in set(tokens) if re.search(rf"\b{re.escape(token)}\b", content))
    return hits / len(set(tokens))


def trend_alignment_passes(story: Any, required_trend: str | None) -> bool:
    """Require an exact phrase or meaningful overlap with the selected topic."""
    normalized_trend = _normalize(required_trend)
    if not normalized_trend:
        return True
    if normalized_trend in story_trend_text(story):
        return True

    tokens = set(trend_tokens(normalized_trend))
    if len(tokens) <= 1:
        return bool(tokens) and trend_alignment_score(story, required_trend) >= 1.0

    required_hits = max(2, math.ceil(len(tokens) * 0.5))
    return trend_alignment_score(story, required_trend) * len(tokens) >= required_hits
