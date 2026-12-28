"""Fail-closed semantic topic checks with an injectable, auditable judge."""
from __future__ import annotations

from collections.abc import Callable


class JudgeConfigurationError(RuntimeError):
    """Raised when semantic validation is requested without a judge."""


def topic_matches(
    brief: str,
    candidate: str,
    *,
    judge: Callable[[str, str], float] | None = None,
    threshold: float = 0.6,
) -> bool:
    """Compare topic and candidate semantics using a configured judge score."""
    if judge is None:
        raise JudgeConfigurationError("A semantic topic judge must be configured")
    if not brief.strip() or not candidate.strip():
        return False
    try:
        score = float(judge(brief, candidate))
    except Exception as exc:
        raise JudgeConfigurationError("Semantic topic judge is unavailable") from exc
    if not 0.0 <= score <= 1.0:
        raise ValueError("Semantic topic judge must return a score from 0 to 1")
    return score >= threshold
