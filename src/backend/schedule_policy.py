"""Channel-local scheduling; callers provide bookings for the requested channel.

Defaults use 10:00–22:00 and at most one upload per day, in Asia/Kolkata
for Sideplot (matching its +05:30 example) and UTC for PlotFlicks. Sideplot's existing uploader requires an explicit offset and has
no fixed window. These conservative defaults are policy choices, not channel
requirements. Windows are half-open and slots are hourly from their start.

YT_SCHEDULE_CONFIG, when set, points to a JSON object replacing all defaults:
{"Channel": {"timezone": "UTC", "window_start": "10:00",
             "window_end": "22:00", "daily_quota": 1}}.
Bookings supplied by the caller must belong only to the requested channel.
"""
import json
import os
from pathlib import Path
from collections import Counter
from datetime import datetime, time, timedelta, timezone
from typing import Iterable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

CHANNEL_TIMEZONES: dict[str, str] = {'Sideplot': 'Asia/Kolkata', 'PlotFlicks': 'UTC'}
CHANNEL_WINDOWS: dict[str, tuple[time, time]] = {name: (time(10), time(22)) for name in CHANNEL_TIMEZONES}
CHANNEL_DAILY_QUOTAS: dict[str, int] = {name: 1 for name in CHANNEL_TIMEZONES}


_FIXED_ZONES = {'UTC': timezone.utc, 'Asia/Kolkata': timezone(timedelta(hours=5, minutes=30))}


def _zone(name: str):
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:  # tzdata missing (Windows): built-in channel zones have no DST, so fixed offsets are exact
        if name in _FIXED_ZONES:
            return _FIXED_ZONES[name]
        raise


class AmbiguousLocalTime(ValueError):
    """A local wall time falls in a daylight-saving gap or fold."""


class NoSlotAvailable(Exception):
    """No slot is available within the scheduling horizon."""


def _utc(moment: datetime) -> datetime:
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError('timestamps must be timezone-aware')
    return moment.astimezone(timezone.utc)


def _local_to_utc(wall: datetime, zone: ZoneInfo) -> datetime:
    candidates = set()
    for fold in (0, 1):
        instant = wall.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc)
        if instant.astimezone(zone).replace(tzinfo=None) == wall:
            candidates.add(instant)
    if len(candidates) != 1:
        raise AmbiguousLocalTime(f'{wall} is ambiguous or nonexistent in {zone.key}')
    return candidates.pop()


def _load_config(path: str) -> tuple[dict, dict, dict]:
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        if not isinstance(data, dict) or not data:
            raise ValueError('expected nonempty channel object')
        zones, windows, quotas = {}, {}, {}
        for name, entry in data.items():
            if not isinstance(name, str) or not name.strip() or not isinstance(entry, dict):
                raise ValueError('invalid channel')
            if set(entry) != {'timezone', 'window_start', 'window_end', 'daily_quota'}:
                raise ValueError(f'invalid fields for {name}')
            zone = entry['timezone']
            if not isinstance(zone, str):
                raise ValueError('timezone must be a string')
            _zone(zone)
            start = time.fromisoformat(entry['window_start'])
            end = time.fromisoformat(entry['window_end'])
            quota = entry['daily_quota']
            if start.tzinfo is not None or end.tzinfo is not None or start >= end or type(quota) is not int or quota < 1:
                raise ValueError(f'invalid window or quota for {name}')
            zones[name], windows[name], quotas[name] = zone, (start, end), quota
        return zones, windows, quotas
    except (OSError, ValueError, TypeError, ZoneInfoNotFoundError) as exc:
        raise ValueError(f'invalid scheduling configuration {path!r}: {exc}') from exc


def next_slot(channel: str, after_utc: datetime, taken: Iterable[datetime]) -> datetime:
    path = os.environ.get('YT_SCHEDULE_CONFIG')
    if path is not None:
        zones, windows, quotas = _load_config(path)
    else:
        zones, windows, quotas = CHANNEL_TIMEZONES, CHANNEL_WINDOWS, CHANNEL_DAILY_QUOTAS
    if channel not in zones or channel not in windows or channel not in quotas:
        raise ValueError(f'missing scheduling configuration for channel {channel!r}')
    start, end = windows[channel]
    quota = quotas[channel]
    if start.tzinfo is not None or end.tzinfo is not None or start >= end or quota < 1:
        raise ValueError(f'invalid scheduling configuration for channel {channel!r}')
    after = _utc(after_utc)
    zone = _zone(zones[channel])
    occupied = {_utc(item) for item in taken}
    counts = Counter(item.astimezone(zone).date() for item in occupied)
    first_day = after.astimezone(zone).date()
    for offset in range(14):
        day = first_day + timedelta(days=offset)
        if counts[day] >= quota:
            continue
        wall = datetime.combine(day, start)
        limit = datetime.combine(day, end)
        while wall < limit:
            # Both possible offsets must be elapsed before skipping a wall time.
            # This keeps a fold's second occurrence from being silently ignored.
            latest = max(wall.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc)
                         for fold in (0, 1))
            if latest <= after:
                wall += timedelta(hours=1)
                continue
            instant = _local_to_utc(wall, zone)
            if instant > after and instant not in occupied:
                return instant
            wall += timedelta(hours=1)
    raise NoSlotAvailable(f'no scheduling slot for {channel!r} within 14 days')
