from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest

from backend import schedule_policy as policy

UTC = timezone.utc


@pytest.fixture
def configured(monkeypatch):
    try:
        ZoneInfo('America/New_York')
    except ZoneInfoNotFoundError:
        pytest.skip('America/New_York zone data is unavailable; install tzdata')
    monkeypatch.setattr(policy, 'CHANNEL_TIMEZONES', {'a': 'America/New_York', 'b': 'America/New_York'})
    monkeypatch.setattr(policy, 'CHANNEL_WINDOWS', {'a': (time(10), time(22)), 'b': (time(10), time(22))})
    monkeypatch.setattr(policy, 'CHANNEL_DAILY_QUOTAS', {'a': 3, 'b': 3})


def test_dst_gap_and_fold_rejected(configured, monkeypatch):
    for day, hour in [(datetime(2026, 3, 8), 2), (datetime(2026, 11, 1), 1)]:
        monkeypatch.setitem(policy.CHANNEL_WINDOWS, 'a', (time(hour, 30), time(hour + 1, 30)))
        with pytest.raises(policy.AmbiguousLocalTime):
            policy.next_slot('a', day.replace(tzinfo=UTC), [])


def test_naive_rejected(configured):
    with pytest.raises(ValueError):
        policy.next_slot('a', datetime(2026, 1, 1), [])
    with pytest.raises(ValueError):
        policy.next_slot('a', datetime(2026, 1, 1, tzinfo=UTC), [datetime(2026, 1, 1)])


def test_overdue_never_past(configured):
    now = datetime(2026, 1, 1, 20, tzinfo=UTC)
    result = policy.next_slot('a', now, [])
    assert result > now and result.tzinfo is UTC


def test_full_horizon_raises(configured):
    start = datetime(2026, 1, 1, 5, tzinfo=UTC)
    bookings = [start + timedelta(days=day, hours=10 + hour) for day in range(14) for hour in (0, 1, 2)]
    with pytest.raises(policy.NoSlotAvailable):
        policy.next_slot('a', start, bookings)


def test_channel_quota_isolated(configured):
    now = datetime(2026, 1, 1, 5, tzinfo=UTC)
    a_bookings = [now + timedelta(hours=10 + h) for h in (0, 1, 2)]
    assert policy.next_slot('b', now, []).date() == now.date()
    assert policy.next_slot('a', now, a_bookings).date() > now.date()


def test_missing_config_rejected(configured):
    with pytest.raises(ValueError, match='configuration'):
        policy.next_slot('missing', datetime(2026, 1, 1, tzinfo=UTC), [])


@pytest.mark.parametrize('after', [datetime(2026, 3, 8, 8, tzinfo=UTC), datetime(2026, 11, 1, 9, tzinfo=UTC)])
def test_elapsed_dst_anomaly_skipped(configured, monkeypatch, after):
    monkeypatch.setitem(policy.CHANNEL_WINDOWS, 'a', (time(1, 30), time(3, 30)))
    assert policy.next_slot('a', after, []) > after


def test_fold_still_rejected_if_second_occurrence_future(configured, monkeypatch):
    monkeypatch.setitem(policy.CHANNEL_WINDOWS, 'a', (time(1, 30), time(2, 30)))
    with pytest.raises(policy.AmbiguousLocalTime):
        policy.next_slot('a', datetime(2026, 11, 1, 5, 45, tzinfo=UTC), [])


def test_default_channels_available():
    assert {'Sideplot', 'ClipNova', 'PlotFlicks'} <= policy.CHANNEL_TIMEZONES.keys()
    for channel in ('Sideplot', 'ClipNova', 'PlotFlicks'):
        assert policy.next_slot(channel, datetime(2026, 1, 1, tzinfo=UTC), []) > datetime(2026, 1, 1, tzinfo=UTC)


def test_json_config_override_and_invalid_fails_closed(monkeypatch, tmp_path):
    path = tmp_path / 'schedule.json'
    monkeypatch.setenv('YT_SCHEDULE_CONFIG', str(path))
    path.write_text('{"custom": {"timezone": "UTC", "window_start": "12:00", "window_end": "14:00", "daily_quota": 1}}')
    assert policy.next_slot('custom', datetime(2026, 1, 1, tzinfo=UTC), []) == datetime(2026, 1, 1, 12, tzinfo=UTC)
    with pytest.raises(ValueError, match='configuration'):
        policy.next_slot('Sideplot', datetime(2026, 1, 1, tzinfo=UTC), [])
    path.write_text('{"custom": {"timezone": "UTC", "window_start": "12:00", "window_end": "14:00", "daily_quota": true}}')
    with pytest.raises(ValueError, match='configuration'):
        policy.next_slot('custom', datetime(2026, 1, 1, tzinfo=UTC), [])
