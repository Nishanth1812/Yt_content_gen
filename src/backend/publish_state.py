"""Single publish state: one SQLite queue for every lane, legacy files imported once.

``default_publish_db()`` is the only place that decides the database path
(``YT_PUBLISH_DB`` or ``src/backend/queue_state.sqlite3``). Slot occupancy, runway
and pause state are all read from that database. Legacy JSON state files
(``src/backend/queue_state.json`` and the per-lane ``~/.*_youtube_schedule_state.json``)
and the old ``~/.publish_queue.sqlite3`` are treated as read-only inputs: they
are imported idempotently (INSERT OR IGNORE, never overwritten, never deleted),
so nothing scheduled is lost or booked twice.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.publish_queue import ACTIVE_STATES, PublishJobSpec, PublishQueue, _utc, approval_digest

DEFAULT_DB = Path(__file__).with_name('queue_state.sqlite3')
LEGACY_QUEUE_DB = Path.home() / '.publish_queue.sqlite3'
LEGACY_LANE_STATE = {
    'Sideplot': Path.home() / '.sideplot_youtube_schedule_state.json',
}
# QA reports for the Shorts lane carry lane "shorts"; its slot policy is PlotFlicks'.
POLICY_CHANNEL = {'shorts': 'PlotFlicks'}


def default_publish_db() -> Path:
    return Path(os.environ.get('YT_PUBLISH_DB') or DEFAULT_DB)


def policy_channel(channel: str) -> str:
    return POLICY_CHANNEL.get(channel, channel)


def _rows(db_path, sql, params=()):
    if not Path(db_path).exists():
        return []
    with contextlib.closing(sqlite3.connect(f'file:{Path(db_path).as_posix()}?mode=ro', uri=True, timeout=30)) as db:
        db.row_factory = sqlite3.Row
        try:
            return db.execute(sql, params).fetchall()
        except sqlite3.OperationalError:  # table missing in a brand-new/foreign file
            return []


def occupied_slots(db_path, channel, exclude_job_id=None) -> list[datetime]:
    """Publish instants of the channel's non-terminal jobs, straight from SQLite."""
    marks = ','.join('?' * len(ACTIVE_STATES))
    rows = _rows(db_path, f'SELECT job_id,publish_at_utc FROM jobs WHERE channel=? AND state IN ({marks})',
                 (channel, *ACTIVE_STATES))
    return [datetime.fromisoformat(r['publish_at_utc']) for r in rows if r['job_id'] != exclude_job_id]


def active_job_for_sha(db_path, channel, sha256):
    """(job_id, publish_at) of a live job for the same master bytes, else None (duplicate guard)."""
    marks = ','.join('?' * len(ACTIVE_STATES))
    rows = _rows(db_path, f'SELECT job_id,publish_at_utc FROM jobs WHERE channel=? AND video_sha256=? AND state IN ({marks}) ORDER BY rowid',
                 (channel, sha256, *ACTIVE_STATES))
    return (rows[0]['job_id'], datetime.fromisoformat(rows[0]['publish_at_utc'])) if rows else None


def occupied_ist_days(db_path, channel) -> set:
    ist = timezone(timedelta(hours=5, minutes=30))
    return {slot.astimezone(ist).date() for slot in occupied_slots(db_path, channel)}


def runway(db_path, channel, now: datetime) -> dict:
    """Future (not yet published) jobs of a channel: count and how many days ahead they reach."""
    future = sorted(s for s in occupied_slots(db_path, channel) if s > now)
    days = max(0.0, (future[-1] - now).total_seconds() / 86400) if future else 0.0
    return {'count': len(future), 'days': round(days, 2), 'last': future[-1].isoformat() if future else None}


# ---------------------------------------------------------------- lane mirror

def lane_key(state_key: str) -> str:
    return hashlib.sha256(state_key.encode('utf-8')).hexdigest()[:16]


def _record_lane(queue: PublishQueue, channel, key, folder, sha, title, publish_at, state, video_id):
    job_id = f'lane:{channel}:{key}'
    with queue._connect() as db:
        db.execute('BEGIN IMMEDIATE')
        # A cancelled/failed row (owner released it) is re-armed; live rows are never overwritten.
        db.execute("INSERT INTO jobs(job_id,channel,video_path,video_sha256,title,description,tags,publish_at_utc,approval_hash,state,youtube_video_id) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
                   "ON CONFLICT(job_id) DO UPDATE SET state=excluded.state,publish_at_utc=excluded.publish_at_utc,youtube_video_id=excluded.youtube_video_id WHERE jobs.state IN ('CANCELLED','FAILED')",
                   (job_id, channel, str(Path(folder) / 'master.mp4'), sha or '', title or '', '', '[]', _utc(publish_at), '', state, video_id))
        queue._audit(db, job_id, 'lane_mirror_' + state.lower())
        db.commit()
    return job_id


def lane_begin(queue: PublishQueue, channel, key, folder, sha, title, publish_at) -> str:
    """Fail-closed intent row (UNCERTAIN) written before a lane uploads; refuses while paused."""
    if queue.is_paused():
        raise RuntimeError('publishing is paused (publish_cli pause); refusing to upload')
    blocked = queue.blocked_until()  # quota/auth deferral set by the V2 scheduler or another lane
    if blocked:
        raise RuntimeError(f'uploads are blocked until {blocked[0]} ({blocked[1]}); refusing to upload')
    return _record_lane(queue, channel, key, folder, sha, title, publish_at, 'UNCERTAIN', None)


def lane_quota_block(queue: PublishQueue, job_id, reset_at: datetime, reason: str = 'quotaExceeded'):
    """YouTube refused the upload for quota (nothing exists remotely): free the day and block every lane until the reset."""
    until = _utc(reset_at)
    with queue._connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("UPDATE jobs SET state='CANCELLED',last_error=? WHERE job_id=? AND state='UNCERTAIN' AND youtube_video_id IS NULL", (reason, job_id))
        db.execute("INSERT INTO settings(key,value) VALUES('blocked_until',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (until + '|' + reason,))
        queue._audit(db, job_id, 'lane_quota_blocked')
        db.commit()


def lane_complete(queue: PublishQueue, job_id, video_id):
    with queue._connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("UPDATE jobs SET state='SCHEDULED',youtube_video_id=? WHERE job_id=? AND state='UNCERTAIN'", (video_id, job_id))
        queue._audit(db, job_id, 'lane_mirror_scheduled')
        db.commit()


def import_lane_state(queue: PublishQueue, channel: str, state_file) -> int:
    """Mirror a legacy lane JSON state into SQLite (read-only on the file, idempotent)."""
    path = Path(state_file)
    if not path.is_file():
        return 0
    try:
        videos = json.loads(path.read_text(encoding='utf-8')).get('videos', {})
    except (OSError, ValueError, AttributeError):
        return 0
    added = 0
    for key, record in videos.items():
        if not isinstance(record, dict) or not record.get('publish_at'):
            continue
        status = str(record.get('status', '')).strip().lower()
        if status not in ('completed', 'upload_uncertain', 'upload_started'):
            continue
        try:
            when = datetime.fromisoformat(str(record['publish_at']).replace('Z', '+00:00'))
            _utc(when)
        except ValueError:
            continue
        state = 'SCHEDULED' if status == 'completed' else 'UNCERTAIN'
        stable = lane_key(key)
        before = len(_rows(queue.db_path, 'SELECT 1 FROM jobs WHERE job_id=?', (f'lane:{channel}:{stable}',)))
        _record_lane(queue, channel, stable, record.get('folder') or key, record.get('master_sha256'),
                     record.get('folder_name') or key, when, state, record.get('video_id'))
        added += 0 if before else 1
    return added


def import_legacy_queue_db(queue: PublishQueue, old_db) -> int:
    """One-shot copy of jobs from the old ~/.publish_queue.sqlite3 into the shared DB (never modifies the old file)."""
    old = Path(old_db)
    if not old.is_file() or old.resolve() == queue.db_path.resolve():
        return 0
    marker = f'imported_legacy_db:{old.resolve()}'
    with queue._connect() as db:
        if db.execute('SELECT 1 FROM settings WHERE key=?', (marker,)).fetchone():
            return 0
    rows = _rows(old, 'SELECT * FROM jobs')
    if not rows:
        return 0
    with contextlib.closing(queue._connect()) as db:
        known = {r[1] for r in db.execute('PRAGMA table_info(jobs)')}
    columns = [c for c in rows[0].keys() if c in known]
    marks = ','.join('?' * len(columns))
    added = 0
    with queue._connect() as db:
        db.execute('BEGIN IMMEDIATE')
        for row in rows:
            added += db.execute(f'INSERT OR IGNORE INTO jobs({",".join(columns)}) VALUES({marks})', [row[c] for c in columns]).rowcount
        for table, cols in (('receipts', 'job_id,youtube_video_id,created_at'), ('reconciliations', 'job_id,outcome,note,created_at')):
            for r in _rows(old, f'SELECT {cols} FROM {table}'):
                db.execute(f'INSERT OR IGNORE INTO {table}({cols}) VALUES({",".join("?" * len(r))})', list(r))
        db.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)', (marker, _utc(datetime.now(timezone.utc))))
        queue._audit(db, None, f'imported_legacy_db:{added}')
        db.commit()
    return added


def migrate_legacy_state(queue: PublishQueue, *, lane_states=None, old_db=LEGACY_QUEUE_DB) -> dict:
    """Run every one-shot, idempotent import. Safe to call on every start."""
    report = {'old_db': import_legacy_queue_db(queue, old_db)}
    for channel, path in (lane_states or LEGACY_LANE_STATE).items():
        report[channel] = import_lane_state(queue, channel, path)
    return report


# -------------------------------------------------------------------- reslot

def reslot_job(queue: PublishQueue, job, now: datetime, lead_minutes: int = 15):
    """Move a claimed job whose publish time passed (before any request) to the next free slot.

    Re-binds the approval digest to the new instant using the run's current QA
    report (``video_path.parent``); raises if that evidence is gone, so the
    caller fails the job closed instead of uploading unapproved bytes.
    """
    from backend.schedule_policy import next_slot
    from pipeline.qa.admission import require_admission

    taken = occupied_slots(queue.db_path, job.channel, exclude_job_id=job.job_id)
    slot = next_slot(policy_channel(job.channel), now + timedelta(minutes=lead_minutes), taken)
    report = require_admission(job.video_path.parent, job.video_path)
    spec = PublishJobSpec(job.channel, job.video_path, job.video_sha256, job.title, job.description,
                          job.tags, slot, '')
    queue.reslot(job.job_id, job.claim_token, slot, approval_digest(spec, report))
    return slot


# ----------------------------------------------------------------- admission

COVER_KEYS = ('cover_path', 'thumbnail_path', 'cover')
COVER_MANIFESTS = ('run_state.json', 'manifest.json', 'post_metadata.json', 'metadata.json', 'package.json')


def resolve_cover(run_dir, video_path) -> Path | None:
    """The run's cover image: a path recorded in its manifest/metadata, else cover.jpg/thumbnail.jpg beside the video."""
    run_dir, video = Path(run_dir), Path(video_path)

    def walk(node, depth=0):
        if isinstance(node, dict):
            for key in COVER_KEYS:
                if isinstance(node.get(key), str):
                    yield node[key]
            if depth < 3:
                for value in node.values():
                    yield from walk(value, depth + 1)

    for name in COVER_MANIFESTS:
        try:
            data = json.loads((run_dir / name).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        for raw in walk(data):
            for candidate in (Path(raw), run_dir / raw, video.parent / raw):
                if candidate.is_file():
                    return candidate
    for name in ('cover.jpg', 'thumbnail.jpg'):
        for base in (video.parent, run_dir):
            if (base / name).is_file():
                return base / name
    return None


def enqueue_short(*, short_id, video_path, run_dir, title, description='', tags=(), thumbnail_path=None,
                  extra=None, channel='shorts', queue_db=None, now=None) -> str:
    """Admit one finished short: hash, free slot, approval digest, thumbnail, then enqueue.

    Everything the queue requires is computed here from the QA report, so a
    caller can no longer hand it half a record. Raises on any admission failure.
    """
    from backend.queue_manager import QueueManager
    from backend.schedule_policy import next_slot
    from pipeline.qa.admission import _stream_sha256, require_admission

    now = now or datetime.now(timezone.utc)
    video = Path(video_path)
    manager = QueueManager(queue_db=queue_db)
    migrate_legacy_state(manager.queue)
    report = require_admission(Path(run_dir), video)
    sha = _stream_sha256(video)
    taken = occupied_slots(manager.queue.db_path, channel)
    slot = next_slot(policy_channel(channel), now + timedelta(hours=1), taken)
    spec = PublishJobSpec(channel, video, sha, title, description, tuple(tags), slot, '')
    digest = approval_digest(spec, report)
    prior = active_job_for_sha(manager.queue.db_path, channel, sha)
    if prior:
        return prior[0]
    record = {
        **(extra or {}), 'id': short_id, 'channel': channel, 'video_path': str(video), 'video_sha256': sha,
        'title': title, 'description': description, 'tags': list(tags), 'publish_at_utc': slot.isoformat(),
        'approval_hash': digest, 'run_dir': str(run_dir),
        'thumbnail_path': str(thumbnail_path) if thumbnail_path else None,
    }
    if not record['thumbnail_path']:
        cover = resolve_cover(run_dir, video)
        record['thumbnail_path'] = str(cover) if cover else None
    manager.add_short(record)
    return manager.get_short(short_id)['job_id']


def backup_db(queue_db, dest_dir, keep: int = 14) -> Path:
    """Consistent daily snapshot via VACUUM INTO; prunes to the newest ``keep`` files."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / f'queue-{datetime.now(timezone.utc):%Y%m%d}.sqlite3'
    if target.exists():
        target.unlink()  # same-day re-run replaces the day's own snapshot only
    with contextlib.closing(sqlite3.connect(queue_db, timeout=30, isolation_level=None)) as db:
        db.execute('VACUUM INTO ?', (str(target),))
    for old in sorted(dest_dir.glob('queue-*.sqlite3'), reverse=True)[keep:]:
        old.unlink()
    return target
