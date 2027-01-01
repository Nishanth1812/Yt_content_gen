"""Preflight for daily_publish: disk/ffmpeg gates generation separately from queue drain."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import ffmpeg, notify
from scripts import daily_publish

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _restore_daily_env(monkeypatch):
    for name in ('YT_NON_INTERACTIVE', 'YT_ENABLE_QUEUE', 'YT_DAILY_RUN', 'CONTENT_ROOT', 'YT_OUTPUT_ROOT', 'YT_PUBLISH_DB'):
        if name in os.environ:
            monkeypatch.setenv(name, os.environ[name])
        else:
            monkeypatch.delenv(name, raising=False)
    yield


def test_disk_anchor_walks_up_from_missing_leaf(tmp_path):
    leaf = tmp_path / 'no' / 'such' / 'dir'
    assert daily_publish.disk_anchor(leaf) == tmp_path


def test_generation_disk_check_paths_include_configured_roots(tmp_path, monkeypatch):
    content = tmp_path / 'content'
    out = tmp_path / 'exports'
    monkeypatch.setenv('CONTENT_ROOT', str(content))
    monkeypatch.setenv('YT_OUTPUT_ROOT', str(out))
    db = tmp_path / 'state' / 'q.sqlite3'
    status = tmp_path / 'status'
    paths = daily_publish.generation_disk_check_paths(repo_root=ROOT, status_dir=status, db_path=db)
    assert content in paths and out in paths and status in paths and db.parent in paths


def test_evaluate_generation_disk_uses_minimum_free_across_drives(tmp_path):
    low_root, high_root = tmp_path / 'low', tmp_path / 'high'
    low_root.mkdir()
    high_root.mkdir()

    def usage(path):
        normalized = str(path).replace('\\', '/')
        return SimpleNamespace(free=5e9 if '/low' in normalized else 50e9)

    report = daily_publish.evaluate_generation_disk([low_root, high_root], min_free_gb=10, usage_fn=usage)
    assert report['free_gb'] == 5.0 and report['low'] is True


def test_low_disk_skips_generation_but_drains_queue(tmp_path, monkeypatch):
    monkeypatch.setenv('YT_PUBLISH_DB', str(tmp_path / 'q.sqlite3'))
    monkeypatch.setattr(ffmpeg, 'preflight', lambda: {})
    monkeypatch.setattr(
        daily_publish,
        'evaluate_generation_disk',
        lambda *a, **k: {'free_gb': 2.0, 'low': True, 'drives': {}, 'missing': []},
    )
    monkeypatch.setattr(daily_publish, 'run_extras', lambda status: None)
    runs, drained, alerts = [], [], []

    def runner(cmd, **k):
        runs.append(cmd)
        return 0

    fake_sched = SimpleNamespace(process_publish_queue_once=lambda channel=None: drained.append(channel) or 'idle')
    monkeypatch.setattr(notify, 'notify', lambda *a, **k: alerts.append(a[0]))
    code = daily_publish.main(
        ['--status-dir', str(tmp_path / 'st'), '--min-free-gb', '10'],
        runner=runner,
        scheduler_factory=lambda db: fake_sched,
        preflight_creds=lambda: {'ok': True},
    )
    status = json.loads((tmp_path / 'st' / 'status.json').read_text())
    assert runs == [] and drained == ['shorts']
    assert status['channels']['shorts']['skipped'] == 'low disk'
    assert 'low_disk' in alerts
    assert code == 1


def test_ffmpeg_preflight_failure_skips_generation_but_drains(tmp_path, monkeypatch):
    monkeypatch.setenv('YT_PUBLISH_DB', str(tmp_path / 'q.sqlite3'))
    monkeypatch.setattr(ffmpeg, 'preflight', lambda: (_ for _ in ()).throw(ffmpeg.FFmpegNotFound('missing')))
    monkeypatch.setattr(
        daily_publish,
        'evaluate_generation_disk',
        lambda *a, **k: {'free_gb': 50.0, 'low': False, 'drives': {}, 'missing': []},
    )
    monkeypatch.setattr(daily_publish, 'run_extras', lambda status: None)
    runs, drained = [], []

    def runner(cmd, **k):
        runs.append(cmd)
        return 0

    fake_sched = SimpleNamespace(process_publish_queue_once=lambda channel=None: drained.append(channel) or 'idle')
    alerts = []
    monkeypatch.setattr(notify, 'notify', lambda *a, **k: alerts.append(a[0]))
    daily_publish.main(
        ['--status-dir', str(tmp_path / 'st'), '--min-free-gb', '0'],
        runner=runner,
        scheduler_factory=lambda db: fake_sched,
        preflight_creds=lambda: {'ok': True},
    )
    assert runs == [] and drained == ['shorts']
    assert 'preflight_failed' in alerts


def test_dry_run_never_notifies_or_touches_queue(tmp_path, monkeypatch):
    """Dry-run plans only: no queue IO, OAuth, alerts, or sensitive values in stdout."""
    monkeypatch.setenv('YT_PUBLISH_DB', str(tmp_path / 'q.sqlite3'))
    monkeypatch.setenv('DISCORD_WEBHOOK_URL', 'http://secret.example/hook')
    monkeypatch.setattr(ffmpeg, 'preflight', lambda: {})
    monkeypatch.setattr(
        daily_publish,
        'evaluate_generation_disk',
        lambda *a, **k: {'free_gb': 50.0, 'low': False, 'drives': {}, 'missing': []},
    )
    cred_calls, alerts, printed = [], [], []
    for name in ('YT_NON_INTERACTIVE', 'YT_ENABLE_QUEUE', 'YT_DAILY_RUN'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(notify, 'notify', lambda *a, **k: alerts.append(a) or True)
    monkeypatch.setattr('builtins.print', lambda *a, **k: printed.append(a[0]))

    code = daily_publish.main(
        ['--dry-run', '--status-dir', str(tmp_path / 'st')],
        runner=lambda *a, **k: pytest.fail('must not generate'),
        scheduler_factory=lambda db: pytest.fail('must not drain'),
        preflight_creds=lambda: cred_calls.append(1) or {'ok': True},
    )
    status = json.loads(printed[0])
    blob = printed[0]
    assert code == 0 and alerts == [] and cred_calls == []
    assert not (tmp_path / 'st').exists() and not (tmp_path / 'q.sqlite3').exists()
    assert os.environ.get('YT_NON_INTERACTIVE') != '1'
    assert os.environ.get('YT_ENABLE_QUEUE') != '1'
    assert 'auth' not in status
    assert 'secret.example' not in blob


def test_dry_run_suppresses_failure_alerts(tmp_path, monkeypatch):
    monkeypatch.setenv('YT_PUBLISH_DB', str(tmp_path / 'q.sqlite3'))
    monkeypatch.setattr(ffmpeg, 'preflight', lambda: (_ for _ in ()).throw(RuntimeError('no ffmpeg')))
    monkeypatch.setattr(
        daily_publish,
        'evaluate_generation_disk',
        lambda *a, **k: {'free_gb': 1.0, 'low': True, 'drives': {}, 'missing': []},
    )
    alerts = []
    monkeypatch.setattr(notify, 'notify', lambda *a, **k: alerts.append(a[0]))
    daily_publish.main(['--dry-run'], runner=lambda *a, **k: pytest.fail('generate'))
    assert alerts == []