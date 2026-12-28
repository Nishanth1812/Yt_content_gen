"""Classify upload errors conservatively to avoid duplicate publications."""

import json
from datetime import datetime
from typing import Literal

from googleapiclient.errors import HttpError

RETRY_BACKOFF_SECONDS = (60, 120)
MAX_ATTEMPTS = 3


class PreRequestNetworkError(Exception):
    """Wrap a transient network failure only when no request was started.

    Callers must not use this marker once an upload request may have begun.
    Unmarked network failures have an unknown outcome and are never retried.
    """


def classify_error(exc: BaseException) -> Literal['retryable', 'fatal', 'quota', 'uncertain']:
    if isinstance(exc, PreRequestNetworkError):
        return 'retryable'
    if isinstance(exc, HttpError):
        try:
            payload = json.loads(exc.content)
            errors = payload.get('error', {}).get('errors', [])
            reasons = {item.get('reason') for item in errors if isinstance(item, dict)}
        except (ValueError, TypeError, AttributeError):
            reasons = set()
        if reasons & {'quotaExceeded', 'rateLimitExceeded'}:
            return 'quota'
        if exc.resp.status in (400, 401, 403):
            return 'fatal'
    return 'uncertain'


def next_backoff(attempt: int) -> int | None:
    """Return seconds after a failed 1-based attempt, or None when exhausted."""
    if not isinstance(attempt, int) or isinstance(attempt, bool) or attempt < 1:
        raise ValueError('attempt must be a positive integer')
    return RETRY_BACKOFF_SECONDS[attempt - 1] if attempt < MAX_ATTEMPTS else None


def next_quota_reset(now: datetime) -> datetime:
    """UTC instant just after the next Pacific midnight, when YouTube daily quota resets."""
    from datetime import datetime, time, timedelta, timezone
    try:
        from zoneinfo import ZoneInfo
        zone = ZoneInfo('America/Los_Angeles')
    except Exception:  # tzdata missing (Windows): UTC-8 is never earlier than the real reset
        zone = timezone(timedelta(hours=-8))
    local = now.astimezone(zone)
    midnight = datetime.combine(local.date() + timedelta(days=1), time(0, 5), tzinfo=zone)
    return midnight.astimezone(timezone.utc)
