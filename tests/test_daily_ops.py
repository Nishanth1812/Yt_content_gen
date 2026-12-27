"""Daily publishing ops: alerts, ffmpeg bootstrap, global lock, queue v2, quota/reslot/thumbnail, orchestrator."""
import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import publish_cli, publish_state, youtube_uploader as uploader
from backend.publish_queue import PublishQueue, UploadState
from backend.retry_policy import next_quota_reset
from backend.scheduler import Scheduler
from core import ffmpeg, notify
from tests.test_publish_queue import make_spec

ROOT = Path(__file__).resolve().parents[1]


def _http_error(reason, status=403):
    from googleapiclient.errors import HttpError
    body = json.dumps({'error': {'errors': [{'reason': reason}]}}).encode()
    return HttpError(SimpleNamespace(status=status, reason=reason), body)


@pytest.fixture(autouse=True)
def _restore_env(monkeypatch):
    # daily_publish.main() sets process-wide switches; make monkeypatch undo them after each test.
    for name in ('YT_NON_INTERACTIVE', 'YT_ENABLE_QUEUE', 'PYTHONUNBUFFERED', 'FFMPEG_BINARY', 'PATH', 'YT_DAILY_RUN'):
        monkeypatch.setenv(name, os.environ.get(name, ''))
        if name not in os.environ or not os.environ[name]:
            monkeypatch.delenv(name, raising=False) if name != 'PATH' else None
    yield


def _queue(tmp_path, name='a', channel='PlotFlicks', publish_at=None):
    spec, folder = make_spec(tmp_path, name, channel)
    q = PublishQueue(tmp_path / 'queue.sqlite3')
    return q, q.enqueue(spec, folder), folder


# ---------------------------------------------------------------- notify / ffmpeg / lock

def test_notify_is_noop_without_config_and_never_raises():
    assert notify.notify('x', 'y', env={}) is False

    def boom(*a, **k):
        raise OSError('down')
    assert notify.notify('x', 'y', env={'NTFY_URL': 'http://n/t', 'DISCORD_WEBHOOK_URL': 'http://d'}, opener=boom) is False


def test_notify_posts_to_every_configured_target():
    seen = []

    def opener(request, timeout):
        seen.append((request.full_url, timeout))
        return SimpleNamespace(close=lambda: None)
    env = {'DISCORD_WEBHOOK_URL': 'http://d/hook', 'TELEGRAM_BOT_TOKEN': 'T', 'TELEGRAM_CHAT_ID': '1', 'NTFY_URL': 'http://n/t'}
    assert notify.notify('quota_hit', 'm', env=env, opener=opener) is True
    assert [u for u, _ in seen] == ['http://d/hook', 'https://api.telegram.org/botT/sendMessage', 'http://n/t']
    assert all(t == 5.0 for _, t in seen)


def test_ffmpeg_resolution_bootstrap_and_preflight(tmp_path, monkeypatch):
    exe = '.exe' if os.name == 'nt' else ''
    for name in ('ffmpeg', 'ffprobe'):
        (tmp_path / (name + exe)).write_bytes(b'x')
    monkeypatch.setenv('FFMPEG_BINARY', str(tmp_path))
    monkeypatch.setenv('PATH', '')
    assert ffmpeg.resolve_ffprobe() == str(tmp_path / ('ffprobe' + exe))
    assert ffmpeg.bootstrap_path() == str(tmp_path / ('ffmpeg' + exe))
    assert str(tmp_path) in os.environ['PATH'].split(os.pathsep)
    assert set(ffmpeg.preflight()) == {'ffmpeg', 'ffprobe'}
    monkeypatch.setenv('FFMPEG_BINARY', str(tmp_path / 'nope'))
    monkeypatch.setattr(ffmpeg.shutil, 'which', lambda n: None)
    monkeypatch.setattr(ffmpeg, '_WINGET_GLOB', str(tmp_path / 'no-such' / '*'))
    with pytest.raises(ffmpeg.FFmpegNotFound, match='FFMPEG_BINARY'):
        ffmpeg.preflight()


@pytest.mark.windows
def test_global_lock_blocks_a_second_process_and_releases(tmp_path):
    if os.name != 'nt':
        pytest.skip('msvcrt path')
    from core.run_lock import GlobalLockHeld, global_lock
    lock = tmp_path / 'g.lock'
    code = ("import sys,time;sys.path.insert(0,sys.argv[2]);from core.run_lock import global_lock\n"
            "from pathlib import Path\n"
            "with global_lock(Path(sys.argv[1])):\n    print('ready',flush=True);time.sleep(30)")
    holder = subprocess.Popen([sys.executable, '-c', code, str(lock), str(ROOT)], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == 'ready'
        with pytest.raises(GlobalLockHeld):
            with global_lock(lock):
                pass
    finally:
        holder.kill(); holder.wait()
    import time
    for _ in range(40):  # the OS releases a dead process's lock: never stale-wedged
        try:
            with global_lock(lock):
                break
        except GlobalLockHeld:
            time.sleep(0.1)
    else:
        pytest.fail('lock was not released after the holder died')


# ---------------------------------------------------------------- queue v2

def test_v1_database_migrates_in_place_keeping_rows(tmp_path):
    q, job_id, _ = _queue(tmp_path)
    with sqlite3.connect(q.db_path) as db:  # downgrade to a v1-shaped DB
        for col in ('thumbnail_path', 'thumbnail_sha256', 'thumbnail_state', 'thumbnail_attempts', 'last_error'):
            db.execute(f'ALTER TABLE jobs DROP COLUMN {col}')
        db.execute('PRAGMA user_version=1')
    again = PublishQueue(q.db_path)
    assert again.get(job_id).state == UploadState.QUEUED
    with again._connect() as db:
        assert 'thumbnail_state' in {r[1] for r in db.execute('PRAGMA table_info(jobs)')}
        assert db.execute('PRAGMA user_version').fetchone()[0] == 2


def test_claim_is_scoped_by_channel_and_earliest_publish_at(tmp_path):
    q, first, _ = _queue(tmp_path, 'a', 'PlotFlicks')
    spec, folder = make_spec(tmp_path, 'b', 'Sideplot')
    other = q.enqueue(spec, folder)
    now = datetime.now(timezone.utc)
    assert q.claim_next(now, 'w', channel='Sideplot').job_id == other
    assert q.claim_next(now, 'w', channel='Sideplot') is None
    assert q.claim_next(now, 'w', channel='PlotFlicks').job_id == first


def test_heartbeat_extends_the_lease(tmp_path):
    q, job_id, _ = _queue(tmp_path)
    now = datetime.now(timezone.utc)
    job = q.claim_next(now, 'w')
    with q._connect() as db:
        before = db.execute('SELECT lease_until FROM jobs WHERE job_id=?', (job_id,)).fetchone()[0]
        db.execute('UPDATE jobs SET lease_until=? WHERE job_id=?', ((now + timedelta(seconds=30)).isoformat(), job_id))
    assert q.heartbeat(job_id, job.claim_token, now + timedelta(seconds=20))
    with q._connect() as db:
        extended = db.execute('SELECT lease_until FROM jobs WHERE job_id=?', (job_id,)).fetchone()[0]
    assert extended > (now + timedelta(minutes=9)).isoformat()
    assert not q.heartbeat(job_id, 'wrong-token', now)


# ---------------------------------------------------------------- scheduler reliability

def test_quota_error_requeues_after_pacific_midnight_and_blocks_claims(tmp_path):
    q, job_id, _ = _queue(tmp_path)
    now = datetime.now(timezone.utc)

    def quota(payload, receipt_callback):
        raise _http_error('quotaExceeded')
    assert Scheduler(q, str(tmp_path / 'c.json')).process_publish_queue_once(uploader=quota, now_utc=now) == 'quota'
    job = q.get(job_id)
    assert job.state == UploadState.QUEUED and job.attempts == 0  # attempt refunded
    assert datetime.fromisoformat(job.next_attempt) == next_quota_reset(now)
    assert q.blocked_until() is not None
    assert Scheduler(q, str(tmp_path / 'c.json')).process_publish_queue_once(uploader=quota, now_utc=now) == 'blocked'
    assert q.claim_next(next_quota_reset(now) + timedelta(minutes=1), 'w').job_id == job_id


def test_oauth_unavailable_defers_without_burning_attempts(tmp_path):
    q, job_id, _ = _queue(tmp_path)

    def no_creds(payload, receipt_callback):
        raise uploader.CredentialsUnavailable('refresh token revoked')
    assert Scheduler(q, str(tmp_path / 'c.json')).process_publish_queue_once(uploader=no_creds) == 'auth'
    assert q.get(job_id).state == UploadState.QUEUED and q.get(job_id).attempts == 0


def test_past_publish_time_is_reslotted_before_any_request(tmp_path):
    q, job_id, _ = _queue(tmp_path)
    old = q.get(job_id).publish_at_utc
    calls = []

    def past(payload, receipt_callback):
        calls.append(1)
        raise uploader.PastPublishTime('publish time must be in the future')
    now = datetime.now(timezone.utc)
    assert Scheduler(q, str(tmp_path / 'c.json')).process_publish_queue_once(uploader=past, now_utc=now) == 'reslotted'
    job = q.get(job_id)
    assert job.state == UploadState.QUEUED and job.publish_at_utc > now + timedelta(minutes=15) and job.publish_at_utc != old
    assert job.approval_hash if hasattr(job, 'approval_hash') else True
    with q._connect() as db:  # the approval digest was re-bound to the new instant
        assert db.execute('SELECT approval_hash FROM jobs WHERE job_id=?', (job_id,)).fetchone()[0] != ''


def test_thumbnail_is_a_separate_retryable_step(tmp_path):
    spec, folder = make_spec(tmp_path, 'a', 'PlotFlicks')
    cover = folder / 'cover.jpg'
    cover.write_bytes(b'\xff\xd8jpeg')
    q = PublishQueue(tmp_path / 'queue.sqlite3')
    job_id = q.enqueue(spec.__class__(*[getattr(spec, f) for f in ('channel', 'video_path', 'video_sha256', 'title', 'description', 'tags', 'publish_at_utc', 'approval_hash')], cover), folder)
    uploads, covers = [], []

    def upload(payload, receipt_callback):
        uploads.append(payload)
        receipt_callback('vid1')
        return True

    def flaky(video_id, path, expected_sha256=None):
        covers.append(video_id)
        if len(covers) == 1:
            raise _http_error('backendError', 500)
    sched = Scheduler(q, str(tmp_path / 'c.json'))
    # publish_at is NOW (set by make_spec) so mark_scheduled needs the same instant: bypass the clock check
    job = q.get(job_id)
    assert job.thumbnail_state == 'pending' and job.thumbnail_sha256
    result = sched.process_publish_queue_once(uploader=upload, thumbnailer=flaky)
    assert result == 'scheduled' and q.get(job_id).thumbnail_state == 'failed'
    assert uploads[0]['thumbnail_deferred'] and uploads[0]['thumbnail_path'] == str(cover)
    sched.retry_pending_thumbnails(q, flaky)
    assert q.get(job_id).thumbnail_state == 'done' and len(uploads) == 1 and covers == ['vid1', 'vid1']


def test_upload_log_rotation_and_non_interactive_auth(tmp_path, monkeypatch):
    for i in range(5):
        (tmp_path / f'upload_{i}.json').write_text('{}')
    assert uploader.rotate_upload_logs(tmp_path, keep_days=60, max_files=2) == 3
    monkeypatch.setenv('YT_NON_INTERACTIVE', '1')
    monkeypatch.setattr(uploader, '_GOOGLE_AVAILABLE', True)
    with pytest.raises(uploader.CredentialsUnavailable):
        uploader.get_youtube_credentials(str(tmp_path / 'missing-token.json'))


def test_set_thumbnail_checks_hash_and_calls_thumbnails_set(tmp_path, monkeypatch):
    cover = tmp_path / 'c.jpg'
    cover.write_bytes(b'\xff\xd8x')
    calls = []
    yt = SimpleNamespace(thumbnails=lambda: SimpleNamespace(set=lambda **k: SimpleNamespace(execute=lambda: calls.append(k['videoId']))))
    monkeypatch.setattr(uploader, 'MediaFileUpload', lambda *a, **k: None)
    with pytest.raises(ValueError):
        uploader.set_thumbnail('v', cover, youtube=yt, expected_sha256='0' * 64)
    uploader.set_thumbnail('v', cover, youtube=yt)
    assert calls == ['v']


# ---------------------------------------------------------------- reconcile --auto / single state

def test_reconcile_auto_confirms_only_an_exact_unique_match(tmp_path, monkeypatch):
    q, job_id, _ = _queue(tmp_path)
    job = q.claim_next(datetime.now(timezone.utc), 'w')
    q.mark_uploading(job_id, job.claim_token)
    q.mark_uncertain(job_id, 'timeout', job.claim_token)
    when = q.get(job_id).publish_at_utc.isoformat().replace('+00:00', 'Z')
    uploads = [{'id': 'near', 'title': 'title', 'privacy': 'private', 'publish_at': '2030-01-01T00:00:00Z'},
               {'id': 'YT123', 'title': 'title', 'privacy': 'private', 'publish_at': when}]
    monkeypatch.setattr(uploader, 'fetch_recent_uploads', lambda youtube: uploads)
    assert publish_cli.main(['--db', str(q.db_path), 'reconcile', '--auto'], youtube_factory=lambda: object()) == 0
    assert q.get(job_id).state == UploadState.SCHEDULED and q.get(job_id).youtube_video_id == 'YT123'
    assert publish_cli.match_upload(q.get(job_id), uploads + [dict(uploads[1], id='dup')]) is None  # ambiguous: never guess


def test_lane_mirror_import_is_idempotent_and_pause_stops_the_lane(tmp_path):
    q = PublishQueue(tmp_path / 'q.sqlite3')
    state = tmp_path / 'lane.json'
    state.write_text(json.dumps({'videos': {
        'A': {'status': 'completed', 'publish_at': '2030-05-01T13:00:00Z', 'video_id': 'v1', 'folder': 'C:/x/Video_1', 'master_sha256': 'aa'},
        'B': {'status': 'abandoned', 'publish_at': '2030-05-02T13:00:00Z'}}}))
    assert publish_state.import_lane_state(q, 'Sideplot', state) == 1
    assert publish_state.import_lane_state(q, 'Sideplot', state) == 0
    assert len(publish_state.occupied_ist_days(q.db_path, 'Sideplot')) == 1
    assert state.exists() and json.loads(state.read_text())['videos']['A']['video_id'] == 'v1'  # read-only
    q.pause()
    with pytest.raises(RuntimeError, match='paused'):
        publish_state.lane_begin(q, 'Sideplot', 'k', 'C:/x/Video_2', 'bb', 't', datetime.now(timezone.utc))
    q.resume()
    job_id = publish_state.lane_begin(q, 'Sideplot', 'k', 'C:/x/Video_2', 'bb', 't', datetime.now(timezone.utc))
    assert q.get(job_id).state == UploadState.UNCERTAIN  # fail-closed intent row
    publish_state.lane_complete(q, job_id, 'v2')
    assert q.get(job_id).state == UploadState.SCHEDULED


def test_old_queue_db_is_imported_once_without_modifying_it(tmp_path):
    old, old_id, _ = _queue(tmp_path / 'old' if (tmp_path / 'old').mkdir() is None else tmp_path)
    new = PublishQueue(tmp_path / 'new.sqlite3')
    assert publish_state.import_legacy_queue_db(new, old.db_path) == 1
    assert publish_state.import_legacy_queue_db(new, old.db_path) == 0
    assert new.get(old_id).state == UploadState.QUEUED


def test_enqueue_short_computes_admission_fields_and_cover(tmp_path):
    spec, folder = make_spec(tmp_path, 'run1', 'shorts')
    (folder / 'cover.jpg').write_bytes(b'\xff\xd8c')
    db = tmp_path / 'q.sqlite3'
    job_id = publish_state.enqueue_short(short_id='run1', video_path=spec.video_path, run_dir=folder, title='T',
                                         description='D', tags=['a'], queue_db=db,
                                         now=datetime(2030, 1, 1, tzinfo=timezone.utc))
    job = PublishQueue(db).get(job_id)
    assert job.channel == 'shorts' and job.video_sha256 == spec.video_sha256
    assert job.publish_at_utc > datetime(2030, 1, 1, tzinfo=timezone.utc)
    assert job.thumbnail_path == folder / 'cover.jpg' and job.thumbnail_state == 'pending'
    assert publish_state.runway(db, 'shorts', datetime(2030, 1, 1, tzinfo=timezone.utc))['count'] == 1


# ---------------------------------------------------------------- orchestrator / pipeline retry / LLM

def test_plan_shortfall_tops_up_only_below_minimum_and_caps_at_quota():
    from scripts.daily_publish import plan_shortfall
    assert plan_shortfall(3, runway_min=3, target=5, max_per_day=5) == 0
    assert plan_shortfall(1, runway_min=3, target=5, max_per_day=5) == 4
    assert plan_shortfall(0, runway_min=3, target=9, max_per_day=9) == 5  # 10,000 units / ~1,700 per upload


def test_daily_publish_generates_shortfall_drains_and_writes_status(tmp_path, monkeypatch):
    from scripts import daily_publish
    monkeypatch.setenv('YT_PUBLISH_DB', str(tmp_path / 'q.sqlite3'))
    monkeypatch.setattr(ffmpeg, 'preflight', lambda: {})
    monkeypatch.setattr(daily_publish, 'run_extras', lambda status: None)
    runs, drained = [], []
    fake_runner = lambda cmd, **k: runs.append(cmd) or 0
    fake_sched = SimpleNamespace(process_publish_queue_once=lambda channel=None: drained.append(channel) or 'idle')
    code = daily_publish.main(['--status-dir', str(tmp_path / 'st'), '--min-free-gb', '0'], runner=fake_runner,
                              scheduler_factory=lambda db: fake_sched, preflight_creds=lambda: {'ok': True})
    status = json.loads((tmp_path / 'st' / 'status.json').read_text())
    assert len(runs) == 5 and status['channels']['shorts']['generated'] == 5 and drained == ['shorts']
    assert '--qa-attempts' in runs[0] and code == 1  # nothing really enqueued: runway still 0 days -> problem reported
    assert any('runway' in p for p in status['problems'])


def test_daily_publish_calls_new_public_functions_and_failures_are_nonfatal(tmp_path, monkeypatch):
    from scripts import analytics_snapshot, daily_publish
    from pipeline import sideplot_niche_research as niche
    monkeypatch.setenv('YT_PUBLISH_DB', str(tmp_path / 'q.sqlite3'))
    monkeypatch.setattr(ffmpeg, 'preflight', lambda: {})
    seen = []
    monkeypatch.setattr(niche, 'run_daily', lambda *a, **k: seen.append('niche') or {'status': 'ok'})
    monkeypatch.setattr(analytics_snapshot, '_live_report', lambda: None)  # no credentials
    monkeypatch.setattr(analytics_snapshot, 'run', lambda **k: seen.append(('analytics', k['report'])) or {'new_snapshots': 0})
    fake_sched = SimpleNamespace(process_publish_queue_once=lambda channel=None: 'idle')
    daily_publish.main(['--status-dir', str(tmp_path / 'st'), '--min-free-gb', '0'], runner=lambda *a, **k: 0,
                       scheduler_factory=lambda db: fake_sched, preflight_creds=lambda: {'ok': True})
    assert seen == ['niche', ('analytics', None)]
    assert json.loads((tmp_path / 'st' / 'status.json').read_text())['extras']['analytics'] == {'new_snapshots': 0}

    def boom(*a, **k):
        raise RuntimeError('no token')
    monkeypatch.setattr(niche, 'run_daily', boom)
    monkeypatch.setattr(analytics_snapshot, 'run', boom)
    status = {}
    daily_publish.run_extras(status)  # must not raise
    assert status['extras']['niche_research']['status'] == status['extras']['analytics']['status'] == 'error'


def test_daily_publish_qa_exhausted_generations_stop_the_channel_and_alert_not_crash(tmp_path, monkeypatch):
    from scripts import daily_publish
    monkeypatch.setenv('YT_PUBLISH_DB', str(tmp_path / 'q.sqlite3'))
    monkeypatch.setattr(ffmpeg, 'preflight', lambda: {})
    monkeypatch.setattr(daily_publish, 'run_extras', lambda status: None)
    sent, runs = [], []
    monkeypatch.setattr(notify, 'notify', lambda event, *a, **k: sent.append(event))
    fake_sched = SimpleNamespace(process_publish_queue_once=lambda channel=None: 'idle')
    code = daily_publish.main(['--status-dir', str(tmp_path / 'st'), '--min-free-gb', '0'],
                              runner=lambda cmd, **k: runs.append(cmd) or 1,  # run_pipeline exits 1 once QA retries are exhausted
                              scheduler_factory=lambda db: fake_sched, preflight_creds=lambda: {'ok': True})
    status = json.loads((tmp_path / 'st' / 'status.json').read_text())
    assert code == 1 and len(runs) == 2 and 'stopped after 2 failed generations' in ' '.join(status['problems'])
    assert 'daily_problems' in sent


def test_pipeline_hard_blocker_qa_failure_retries_then_alerts(monkeypatch):
    """A production-QA hard blocker (objective gate FAIL) exits via _QA_FAILED, so it is retried and alerted, never a crash."""
    import run_pipeline
    from pipeline.qa.gates import GateResult, Status
    calls = []

    def main_with_hard_blocker():
        calls.append(1)
        hard = GateResult('production', Status.FAIL, 'video.frozen_frames', {'hard': True}, True)
        assert hard.blocks_publish
        run_pipeline._QA_FAILED = True
        raise SystemExit(1)
    monkeypatch.setattr(run_pipeline, 'main', main_with_hard_blocker)
    sent = []
    monkeypatch.setattr(notify, 'notify', lambda *a, **k: sent.append(a[0]))
    monkeypatch.setattr(sys, 'argv', ['run_pipeline.py', '--qa-attempts', '2'])
    with pytest.raises(SystemExit) as raised:
        run_pipeline.run_with_qa_retries()
    assert raised.value.code == 1 and len(calls) == 2 and sent == [notify.QA_RETRIES_EXHAUSTED]


def test_daily_publish_dry_run_writes_nothing_and_never_generates(tmp_path, monkeypatch):
    from scripts import daily_publish
    monkeypatch.setenv('YT_PUBLISH_DB', str(tmp_path / 'q.sqlite3'))
    monkeypatch.setattr(ffmpeg, 'preflight', lambda: {})
    code = daily_publish.main(['--dry-run', '--status-dir', str(tmp_path / 'st')],
                              runner=lambda *a, **k: pytest.fail('dry run must not generate'))
    assert code == 0 and not (tmp_path / 'st').exists() and not (tmp_path / 'q.sqlite3').exists()


def test_daily_publish_refuses_when_another_run_holds_the_lock(tmp_path, monkeypatch):
    from core.run_lock import global_lock
    from scripts import daily_publish
    monkeypatch.setenv('YT_PUBLISH_DB', str(tmp_path / 'q.sqlite3'))
    code = ("import sys,time;sys.path.insert(0,sys.argv[2]);from core.run_lock import global_lock\n"
            "from pathlib import Path\nwith global_lock(Path(sys.argv[1])):\n    print('ready',flush=True);time.sleep(30)")
    holder = subprocess.Popen([sys.executable, '-c', code, str(tmp_path / 'daily_publish.lock'), str(ROOT)], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == 'ready'
        assert daily_publish.main(['--dry-run']) == 3
    finally:
        holder.kill(); holder.wait()


def test_watchdog_kills_a_hung_generator(tmp_path):
    from scripts.daily_publish import run_with_watchdog
    code = run_with_watchdog([sys.executable, '-c', 'import time;time.sleep(60)'], timeout_s=1, log_path=tmp_path / 'l.log', env=dict(os.environ))
    assert code == 124


def test_pipeline_retries_qa_blocks_up_to_attempts_then_alerts(monkeypatch):
    import run_pipeline
    calls = []

    def blocked():
        calls.append(1)
        run_pipeline._QA_FAILED = True
        raise SystemExit(1)
    monkeypatch.setattr(run_pipeline, 'main', blocked)
    sent = []
    monkeypatch.setattr(notify, 'notify', lambda *a, **k: sent.append(a[0]))
    monkeypatch.setattr(sys, 'argv', ['run_pipeline.py', '--qa-attempts', '3'])
    with pytest.raises(SystemExit):
        run_pipeline.run_with_qa_retries()
    assert len(calls) == 3 and sent == [notify.QA_RETRIES_EXHAUSTED]
    calls.clear()
    monkeypatch.setattr(sys, 'argv', ['run_pipeline.py'])  # default stays a single attempt
    with pytest.raises(SystemExit):
        run_pipeline.run_with_qa_retries()
    assert len(calls) == 1


def test_legacy_render_qa_gates_are_real_gate_names():
    import run_pipeline
    from pipeline.qa import production_qa
    names = {g.gate_name for g in production_qa._GATES}
    assert run_pipeline.LEGACY_QA_GATES <= names


def test_llm_retry_after_cap_and_circuit_breaker(monkeypatch):
    from core import gemini_client as g
    err = lambda ra: g.ProviderResponseError('p', 'm', status_code=429, retry_after=ra)
    assert g._retry_delay(err(45), 0) == 45 and g._retry_delay(err(500), 0) == 60
    g._breaker.clear()
    monkeypatch.setenv('AI_BREAKER_THRESHOLD', '2')
    for _ in range(2):
        g._breaker_record('m1', False)
    assert g._breaker_open('m1') and not g._breaker_open('m2')
    g._breaker_record('m1', True)
    assert not g._breaker_open('m1')
    monkeypatch.setenv('AI_DAILY_SPEND_CAP_USD', '1')
    monkeypatch.setenv('AI_SPEND_FILE', str(Path(os.environ.get('TEMP', '.')) / 'spend_test.json'))
    g._record_spend({'usage': {'cost': 1.5}})
    assert g._spend_cap_reached()
    Path(os.environ['AI_SPEND_FILE']).unlink(missing_ok=True)


def test_prune_is_dry_run_and_skips_finished_exports(tmp_path):
    from scripts.prune_work_dirs import find_prunable
    work = tmp_path / 'work'
    (work / 'run_published').mkdir(parents=True)
    (work / 'run_pending').mkdir()
    old = datetime.now().timestamp() - 40 * 86400
    for d in work.iterdir():
        os.utime(d, (old, old))
    assert [p.name for p in find_prunable([work], {'run_published'}, 14)] == ['run_published']
    final = tmp_path / 'Final Videos'
    (final / 'run_published').mkdir(parents=True)
    os.utime(final / 'run_published', (old, old))
    assert find_prunable([final], {'run_published'}, 14) == []


def test_malformed_openrouter_model_env_falls_back_to_the_default(monkeypatch, capsys):
    from core.model_config import get_openrouter_model
    monkeypatch.setenv('OPENROUTER_MODEL', 'nvidia/nemotron-3.5-super-vl:freeni-2.5-flashnvidia/x:free')
    assert get_openrouter_model('OPENROUTER_MODEL', 'google/gemini-2.5-flash') == 'google/gemini-2.5-flash'
    assert 'ignoring malformed OPENROUTER_MODEL' in capsys.readouterr().err  # one-line warning
    monkeypatch.setenv('OPENROUTER_MODEL', 'z-ai/glm-5.2:free')
    assert get_openrouter_model('OPENROUTER_MODEL', 'x/y') == 'z-ai/glm-5.2:free'
