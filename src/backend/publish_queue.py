"""Durable, fail-closed publishing queue.

Workers must pass the ``claim_token`` returned by ``claim_next`` to
``mark_uploading``, ``record_receipt``, ``mark_scheduled``,
``mark_uncertain`` and ``mark_failed``. An expired token can only record a
late receipt on its own uncertain upload; it cannot perform other transitions.
Approval is a path-independent binding digest, not human authentication.
The authority for human approval is deferred. The digest intentionally binds
the scheduled UTC instant; QA generation timestamps are excluded.
"""
import hashlib
import json
import sqlite3
import uuid
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path

from pipeline.qa.gates import require_publishable
from pipeline.qa.admission import require_admission, _stream_sha256


class UploadState(str, Enum):
    QUEUED = 'QUEUED'
    CLAIMED = 'CLAIMED'
    UPLOADING = 'UPLOADING'
    UNCERTAIN = 'UNCERTAIN'
    SCHEDULED = 'SCHEDULED'
    FAILED = 'FAILED'
    CANCELLED = 'CANCELLED'


@dataclass(frozen=True)
class PublishJobSpec:
    channel: str
    video_path: Path
    video_sha256: str
    title: str
    description: str
    tags: tuple[str, ...]
    publish_at_utc: datetime
    approval_hash: str
    # Optional cover. Not part of approval_digest (that would invalidate every
    # existing approval); the SHA-256 is re-checked right before thumbnails.set.
    thumbnail_path: Path | None = None
    thumbnail_sha256: str | None = None


@dataclass(frozen=True)
class PublishJob:
    job_id: str
    channel: str
    video_path: Path
    video_sha256: str
    title: str
    description: str
    tags: tuple[str, ...]
    publish_at_utc: datetime
    state: UploadState
    attempts: int
    youtube_video_id: str | None
    claim_token: str | None = None
    thumbnail_path: Path | None = None
    thumbnail_sha256: str | None = None
    thumbnail_state: str | None = None  # None (no cover) | pending | done | failed
    next_attempt: str | None = None


def _utc(value):
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('timestamp must be timezone-aware')
    return value.astimezone(timezone.utc).isoformat()


def _qa_evidence(value):
    """Keep digest/size evidence and structural names, never paths or timestamps."""
    if not isinstance(value, dict):
        return {}
    result = {}
    for key, item in sorted(value.items()):
        if key in ('sha256', 'video_sha256', 'size', 'size_bytes'):
            result[key] = item
        elif isinstance(item, dict):
            nested = _qa_evidence(item)
            if nested:
                result[key] = nested
    return result


def approval_digest(spec, report):
    """Bind publish inputs to path-independent QA evidence; this is not a signature."""
    gates = [{'gate_id': result.gate_id, 'status': result.status.value,
              'blocks_publish': result.blocks_publish,
              'evidence': _qa_evidence(result.evidence)} for result in report.results]
    gates.sort(key=lambda gate: json.dumps(gate, sort_keys=True, separators=(',', ':')))
    data = {'qa': {'lane': report.lane, 'blocks_publish': report.blocks_publish, 'gates': gates},
            'channel': spec.channel, 'video_sha256': spec.video_sha256,
            'publish_at_utc': _utc(spec.publish_at_utc), 'title': spec.title,
            'description': spec.description, 'tags': list(spec.tags)}
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')).hexdigest()


SCHEMA_VERSION = 2
LEASE_MINUTES = 10
ACTIVE_STATES = ('QUEUED', 'CLAIMED', 'UPLOADING', 'UNCERTAIN', 'SCHEDULED')
REENQUEUE_IDEMPOTENT = frozenset({'QUEUED', 'CLAIMED', 'UPLOADING', 'SCHEDULED'})
REENQUEUE_FORBIDDEN = frozenset({'FAILED', 'CANCELLED', 'UNCERTAIN'})
THUMBNAIL_MAX_ATTEMPTS = 5
THUMBNAIL_BACKOFF_SECONDS = (60, 120, 300, 600, 900)


class PublishQueue:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        with self._connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0, 1, SCHEMA_VERSION):
                raise ValueError('unsupported queue schema')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS jobs (job_id TEXT PRIMARY KEY, channel TEXT NOT NULL, video_path TEXT NOT NULL, video_sha256 TEXT NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL, tags TEXT NOT NULL, publish_at_utc TEXT NOT NULL, approval_hash TEXT NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, youtube_video_id TEXT, claim_token TEXT, lease_until TEXT, next_attempt TEXT);
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS legacy_records (id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS receipts (job_id TEXT PRIMARY KEY, youtube_video_id TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS reconciliations (job_id TEXT NOT NULL, outcome TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS audit_events (id INTEGER PRIMARY KEY, job_id TEXT, event TEXT NOT NULL, created_at TEXT NOT NULL);
            ''')
            # v2: thumbnail columns. ALTER is additive, so a v1 DB (and its rows) migrates in place.
            have = {row[1] for row in db.execute('PRAGMA table_info(jobs)')}
            for column, ddl in (('thumbnail_path', 'TEXT'), ('thumbnail_sha256', 'TEXT'),
                                ('thumbnail_state', 'TEXT'), ('thumbnail_attempts', 'INTEGER NOT NULL DEFAULT 0'),
                                ('thumbnail_next_attempt', 'TEXT'), ('last_error', 'TEXT')):
                if column not in have:
                    db.execute(f'ALTER TABLE jobs ADD COLUMN {column} {ddl}')
            db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')

    def _connect(self):
        db = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        return db

    def _audit(self, db, job_id, event):
        db.execute('INSERT INTO audit_events(job_id,event,created_at) VALUES(?,?,?)', (job_id, event, _utc(datetime.now(timezone.utc))))

    @staticmethod
    def _active_conflict(db, channel, *, video_sha256=None, publish_at_utc=None, exclude_job_id=None):
        """Another non-terminal job on the same channel sharing media or slot, else None."""
        marks = ','.join('?' * len(ACTIVE_STATES))
        base = f'channel=? AND state IN ({marks})'
        params = [channel, *ACTIVE_STATES]
        if exclude_job_id:
            base += ' AND job_id!=?'
            params.append(exclude_job_id)
        if video_sha256:
            row = db.execute(f'SELECT job_id FROM jobs WHERE {base} AND video_sha256=? LIMIT 1', (*params, video_sha256)).fetchone()
            if row:
                return row['job_id']
        if publish_at_utc:
            row = db.execute(f'SELECT job_id FROM jobs WHERE {base} AND publish_at_utc=? LIMIT 1', (*params, publish_at_utc)).fetchone()
            if row:
                return row['job_id']
        return None

    def _write_adapter_record(self, db, adapter_record, job_id):
        if adapter_record is None:
            return
        record_id, payload = adapter_record
        record = json.loads(payload)
        record['job_id'] = job_id
        serialized = json.dumps(record)
        if not db.execute('INSERT OR IGNORE INTO legacy_records(id,data) VALUES(?,?)', (record_id, serialized)).rowcount:
            existing = db.execute('SELECT data FROM legacy_records WHERE id=?', (record_id,)).fetchone()
            if existing and json.loads(existing[0]).get('job_id') not in (None, job_id):
                raise ValueError('adapter record id conflicts with a different publishing job')

    def enqueue(self, job_spec, run_dir, *, adapter_record=None, enforce_active_media=True):
        digest = _stream_sha256(job_spec.video_path)
        if digest != job_spec.video_sha256 or not job_spec.approval_hash:
            raise ValueError('media or approval binding digest mismatch; human approval authority is deferred')
        instant = _utc(job_spec.publish_at_utc)
        # The identity contract uses delimiter-free concatenation.
        key = hashlib.sha256((job_spec.channel + digest + instant).encode('utf-8')).hexdigest()
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            existing = db.execute('SELECT channel,video_sha256,approval_hash,state FROM jobs WHERE job_id=?', (key,)).fetchone()
            if existing:
                if existing['channel'] != job_spec.channel or existing['video_sha256'] != digest:
                    raise ValueError('existing identity differs from channel or media')
                if existing['approval_hash'] != job_spec.approval_hash:
                    raise ValueError('approval binding digest changed; human approval authority is deferred')
                state = existing['state']
                if state in REENQUEUE_FORBIDDEN:
                    raise ValueError(f'job is in terminal state {state}; reconcile or cancel before re-enqueue')
                if state not in REENQUEUE_IDEMPOTENT:
                    raise ValueError(f'job state {state} cannot be re-enqueued')
                self._write_adapter_record(db, adapter_record, key)
                self._audit(db, key, 'enqueue_idempotent')
                db.commit()
                return key
            conflict = self._active_conflict(
                db, job_spec.channel,
                video_sha256=digest if enforce_active_media else None,
                publish_at_utc=instant,
            )
            if conflict:
                raise ValueError('active job already occupies this channel media or publish slot')
            report = require_publishable(run_dir)
            admitted = require_admission(run_dir, job_spec.video_path)
            if report != admitted or report.lane.casefold() != job_spec.channel.casefold():
                raise ValueError('QA report lane or identity mismatch')
            if job_spec.approval_hash != approval_digest(job_spec, report):
                raise ValueError('approval digest mismatch: binding only, not human authentication; human approval authority is deferred')
            thumb = job_spec.thumbnail_path
            thumb_sha = (job_spec.thumbnail_sha256 or _stream_sha256(Path(thumb))) if thumb else None
            conflict = self._active_conflict(
                db, job_spec.channel,
                video_sha256=digest if enforce_active_media else None,
                publish_at_utc=instant,
            )
            if conflict:
                raise ValueError('active job already occupies this channel media or publish slot')
            db.execute('INSERT INTO jobs(job_id,channel,video_path,video_sha256,title,description,tags,publish_at_utc,approval_hash,state,thumbnail_path,thumbnail_sha256,thumbnail_state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)', (key, job_spec.channel, str(job_spec.video_path), digest, job_spec.title, job_spec.description, json.dumps(job_spec.tags), instant, job_spec.approval_hash, UploadState.QUEUED.value, str(thumb) if thumb else None, thumb_sha, 'pending' if thumb else None))
            self._write_adapter_record(db, adapter_record, key)
            self._audit(db, key, 'enqueued'); db.commit()
        return key

    def get(self, job_id):
        with self._connect() as db:
            row = db.execute('SELECT * FROM jobs WHERE job_id=?', (job_id,)).fetchone()
        if row is None: raise KeyError(job_id)
        return PublishJob(row['job_id'], row['channel'], Path(row['video_path']), row['video_sha256'], row['title'], row['description'], tuple(json.loads(row['tags'])), datetime.fromisoformat(row['publish_at_utc']), UploadState(row['state']), row['attempts'], row['youtube_video_id'], row['claim_token'], Path(row['thumbnail_path']) if row['thumbnail_path'] else None, row['thumbnail_sha256'], row['thumbnail_state'], row['next_attempt'])

    def claim_next(self, now_utc, worker_id, channel=None):
        """Claim the earliest-due QUEUED job (optionally only ``channel``'s)."""
        now = _utc(now_utc)
        if not worker_id: raise ValueError('worker required')
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            expired = db.execute("SELECT job_id,state FROM jobs WHERE state IN ('CLAIMED','UPLOADING') AND lease_until<=?", (now,)).fetchall()
            for row in expired:
                state = 'QUEUED' if row['state'] == 'CLAIMED' else 'UNCERTAIN'
                db.execute("UPDATE jobs SET state=?,claim_token=CASE WHEN ?='UNCERTAIN' THEN claim_token ELSE NULL END,lease_until=NULL WHERE job_id=?", (state, state, row['job_id']))
                self._audit(db, row['job_id'], 'lease_expired_' + state.lower())
            paused = db.execute("SELECT value FROM settings WHERE key='paused'").fetchone()
            blocked = db.execute("SELECT value FROM settings WHERE key='blocked_until'").fetchone()
            if (paused and paused[0] == '1') or (blocked and blocked[0].split('|')[0] > now):
                row = None
            else:
                row = db.execute("SELECT job_id FROM jobs WHERE state='QUEUED' AND (next_attempt IS NULL OR next_attempt<=?) AND (? IS NULL OR channel=?) ORDER BY publish_at_utc, rowid LIMIT 1", (now, channel, channel)).fetchone()
            if row:
                token = uuid.uuid4().hex
                db.execute("UPDATE jobs SET state='CLAIMED',claim_token=?,lease_until=?,attempts=attempts+1 WHERE job_id=?", (token, _utc(now_utc + timedelta(minutes=LEASE_MINUTES)), row['job_id']))
                self._audit(db, row['job_id'], 'claimed')
            db.commit()
        return self.get(row['job_id']) if row else None

    def _transition(self, job_id, token, allowed, state, event, *, remote=None, retry_at=None, check=None):
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM jobs WHERE job_id=?', (job_id,)).fetchone()
            if not row or row['state'] not in allowed or not token or row['claim_token'] != token or row['lease_until'] <= _utc(datetime.now(timezone.utc)):
                raise ValueError('invalid or stale claim')
            if check: check(db, row)
            db.execute('UPDATE jobs SET state=?,youtube_video_id=COALESCE(?,youtube_video_id),next_attempt=? WHERE job_id=?', (state, remote, retry_at, job_id))
            self._audit(db, job_id, event); db.commit()

    def mark_uploading(self, job_id, claim_token):
        def check(db, row):
            paused = db.execute("SELECT value FROM settings WHERE key='paused'").fetchone()
            if paused and paused[0] == '1': raise ValueError('queue paused')
        self._transition(job_id, claim_token, ('CLAIMED',), 'UPLOADING', 'upload_intent', check=check)

    def is_paused(self):
        """Read the durable queue pause flag from SQLite."""
        with self._connect() as db:
            row = db.execute("SELECT value FROM settings WHERE key='paused'").fetchone()
        return bool(row and row[0] == '1')

    def release_claim(self, job_id, claim_token):
        """Return a claimed, not-yet-uploading job to the queue."""
        self._transition(job_id, claim_token, ('CLAIMED',), 'QUEUED', 'claim_released')

    def mark_pre_request_failure(self, job_id, error, claim_token):
        """Retry only when the caller proves no upload request was started."""
        from backend.retry_policy import next_backoff

        def check(db, row):
            if row['youtube_video_id']:
                raise ValueError('a receipt exists; the upload outcome is not deferrable')

        job = self.get(job_id)
        delay = next_backoff(job.attempts)
        retry = delay is not None
        retry_at = _utc(datetime.now(timezone.utc) + timedelta(seconds=delay)) if retry else None
        self._transition(job_id, claim_token, ('UPLOADING',), 'QUEUED' if retry else 'FAILED',
                         'pre_request_retry' if retry else 'pre_request_failed', retry_at=retry_at, check=check)

    def mark_upload_rejected(self, job_id, claim_token):
        """Record a definitive API rejection with no created upload."""
        self._transition(job_id, claim_token, ('UPLOADING',), 'FAILED', 'upload_rejected')

    def record_receipt(self, job_id, youtube_video_id, claim_token):
        if not youtube_video_id or not claim_token: raise ValueError('remote ID and claim token required')
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM jobs WHERE job_id=?', (job_id,)).fetchone()
            if not row or row['claim_token'] != claim_token or row['state'] not in ('UPLOADING', 'UNCERTAIN') or row['youtube_video_id']:
                raise ValueError('invalid claim or existing receipt')
            if row['state'] == 'UPLOADING' and row['lease_until'] <= _utc(datetime.now(timezone.utc)):
                db.execute("UPDATE jobs SET state='UNCERTAIN',lease_until=NULL WHERE job_id=?", (job_id,))
            now = _utc(datetime.now(timezone.utc))
            db.execute('INSERT INTO receipts VALUES(?,?,?)', (job_id, youtube_video_id, now))
            db.execute('UPDATE jobs SET youtube_video_id=? WHERE job_id=?', (youtube_video_id, job_id))
            self._audit(db, job_id, 'receipt_recorded'); db.commit()

    def mark_scheduled(self, job_id, youtube_video_id, privacy, publish_at_utc, claim_token):
        def check(db, row):
            if privacy != 'private' or _utc(publish_at_utc) != row['publish_at_utc'] or not youtube_video_id or row['youtube_video_id'] != youtube_video_id: raise ValueError('remote verification mismatch')
        self._transition(job_id, claim_token, ('UPLOADING',), 'SCHEDULED', 'scheduled', check=check)

    def mark_uncertain(self, job_id, reason, claim_token):
        self._transition(job_id, claim_token, ('UPLOADING',), 'UNCERTAIN', 'uncertain')

    def mark_failed(self, job_id, error, retryable, claim_token):
        job = self.get(job_id)
        if job.state == UploadState.UPLOADING:
            return self.mark_uncertain(job_id, error, claim_token)
        retry = retryable and job.attempts < 3
        next_at = _utc(datetime.now(timezone.utc) + timedelta(seconds=60 * 2 ** (job.attempts - 1))) if retry else None
        self._transition(job_id, claim_token, ('CLAIMED',), 'QUEUED' if retry else 'FAILED', 'retry' if retry else 'failed', retry_at=next_at)

    def heartbeat(self, job_id, claim_token, now_utc=None):
        """Extend the lease of a live claim; False if the claim is no longer ours."""
        now_utc = now_utc or datetime.now(timezone.utc)
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            changed = db.execute("UPDATE jobs SET lease_until=? WHERE job_id=? AND claim_token=? AND state IN ('CLAIMED','UPLOADING') AND lease_until>?",
                                 (_utc(now_utc + timedelta(minutes=LEASE_MINUTES)), job_id, claim_token, _utc(now_utc))).rowcount
            db.commit()
        return bool(changed)

    def defer_before_request(self, job_id, claim_token, retry_at, reason, *, block_all=False):
        """Requeue an UPLOADING job whose upload provably never started (quota, auth).

        The attempt is refunded so waiting for a quota reset cannot exhaust the
        retry budget. ``block_all`` also stops every claim until ``retry_at``
        (the quota is project-wide), without touching the owner's pause flag.
        """
        until = _utc(retry_at)

        def check(db, row):
            if row['youtube_video_id']:
                raise ValueError('a receipt exists; the upload outcome is not deferrable')
            db.execute('UPDATE jobs SET attempts=MAX(attempts-1,0),last_error=? WHERE job_id=?', (reason[:300], job_id))
            if block_all:
                db.execute("INSERT INTO settings(key,value) VALUES('blocked_until',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (until + '|' + reason[:100],))
        self._transition(job_id, claim_token, ('UPLOADING',), 'QUEUED', 'deferred', retry_at=until, check=check)

    def blocked_until(self):
        """(until_iso, reason) while claims are blocked by a quota/auth deferral, else None."""
        with self._connect() as db:
            row = db.execute("SELECT value FROM settings WHERE key='blocked_until'").fetchone()
        if not row:
            return None
        until, _, reason = row[0].partition('|')
        return (until, reason) if until > _utc(datetime.now(timezone.utc)) else None

    def reslot(self, job_id, claim_token, new_publish_at, approval_hash):
        """Requeue a job whose publish time passed before any request, at a new slot with a re-bound digest."""
        instant = _utc(new_publish_at)

        def check(db, row):
            if row['youtube_video_id']:
                raise ValueError('a receipt exists; the job cannot be re-slotted')
            conflict = self._active_conflict(db, row['channel'], publish_at_utc=instant, exclude_job_id=job_id)
            if conflict:
                raise ValueError('active job already occupies this channel publish slot')
            db.execute('UPDATE jobs SET publish_at_utc=?,approval_hash=?,attempts=MAX(attempts-1,0) WHERE job_id=?', (instant, approval_hash, job_id))
        self._transition(job_id, claim_token, ('CLAIMED', 'UPLOADING'), 'QUEUED', 'reslotted', check=check)

    def pending_thumbnails(self, channel=None, now_utc=None):
        now = _utc(now_utc or datetime.now(timezone.utc))
        with self._connect() as db:
            rows = db.execute(
                "SELECT job_id FROM jobs WHERE state='SCHEDULED' AND youtube_video_id IS NOT NULL "
                "AND thumbnail_state IN ('pending','failed') AND thumbnail_attempts<? "
                "AND (thumbnail_next_attempt IS NULL OR thumbnail_next_attempt<=?) "
                "AND (? IS NULL OR channel=?) ORDER BY rowid",
                (THUMBNAIL_MAX_ATTEMPTS, now, channel, channel),
            ).fetchall()
        return [row[0] for row in rows]

    def record_thumbnail(self, job_id, ok, error=None, now_utc=None):
        """Record the outcome of the separate thumbnails.set step (never touches the video state)."""
        now_utc = now_utc or datetime.now(timezone.utc)
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT thumbnail_attempts FROM jobs WHERE job_id=?', (job_id,)).fetchone()
            attempts = (row['thumbnail_attempts'] + 1) if row else 1
            next_at = None
            if not ok and attempts < THUMBNAIL_MAX_ATTEMPTS and attempts > 1:
                idx = min(attempts - 2, len(THUMBNAIL_BACKOFF_SECONDS) - 1)
                next_at = _utc(now_utc + timedelta(seconds=THUMBNAIL_BACKOFF_SECONDS[idx]))
            db.execute(
                'UPDATE jobs SET thumbnail_state=?,thumbnail_attempts=thumbnail_attempts+1,'
                'thumbnail_next_attempt=?,last_error=? WHERE job_id=?',
                ('done' if ok else 'failed', next_at, None if ok else (error or '')[:300], job_id),
            )
            self._audit(db, job_id, 'thumbnail_done' if ok else 'thumbnail_failed'); db.commit()

    def reconcile(self, job_id, outcome, youtube_video_id, note):
        if not note or not note.strip() or outcome not in ('uploaded', 'not_uploaded') or (outcome == 'uploaded' and not youtube_video_id) or (outcome == 'not_uploaded' and youtube_video_id): raise ValueError('outcome, note and uploaded ID required')
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM jobs WHERE job_id=?', (job_id,)).fetchone()
            if not row or row['state'] != 'UNCERTAIN': raise ValueError('job is not uncertain')
            lane_mirror = job_id.startswith('lane:')  # ledger row of a lane that uploads itself
            if outcome == 'not_uploaded' and not row['approval_hash'] and not lane_mirror:
                raise ValueError('legacy job requires reapproval before it can be queued')
            if row['youtube_video_id'] and (outcome != 'uploaded' or row['youtube_video_id'] != youtube_video_id): raise ValueError('receipt conflicts with reconciliation')
            db.execute('UPDATE jobs SET state=?,youtube_video_id=?,claim_token=NULL,lease_until=NULL,next_attempt=NULL WHERE job_id=?', ('SCHEDULED' if outcome == 'uploaded' else ('CANCELLED' if lane_mirror else 'QUEUED'), youtube_video_id if outcome == 'uploaded' else None, job_id))
            db.execute('INSERT INTO reconciliations VALUES(?,?,?,?)', (job_id, outcome, note, _utc(datetime.now(timezone.utc))))
            self._audit(db, job_id, 'reconciled_' + outcome); db.commit()

    def resolve_blocked(self, job_id, approval_digest, note):
        if not isinstance(note, str) or not note.strip() or not approval_digest:
            raise ValueError('approval digest and reconciliation note required')
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM jobs WHERE job_id=?', (job_id,)).fetchone()
            if not row or not job_id.startswith('legacy:') or row['state'] != 'UNCERTAIN' or row['approval_hash'] or row['youtube_video_id']:
                raise ValueError('job is not a blocked legacy job without a receipt')
            path = Path(row['video_path'])
            report = require_admission(path.parent, path)
            digest = _stream_sha256(path)
            if report.lane.casefold() != row['channel'].casefold() or (row['video_sha256'] and row['video_sha256'] != digest):
                raise ValueError('legacy media or channel mismatch')
            spec = PublishJobSpec(row['channel'], path, digest, row['title'], row['description'], tuple(json.loads(row['tags'])), datetime.fromisoformat(row['publish_at_utc']), approval_digest)
            if globals()['approval_digest'](spec, report) != approval_digest:
                raise ValueError('approval digest mismatch')
            db.execute("UPDATE jobs SET state='QUEUED', approval_hash=?, video_sha256=? WHERE job_id=?", (approval_digest, digest, job_id))
            db.execute('INSERT INTO reconciliations VALUES(?,?,?,?)', (job_id, 'not_uploaded', note, _utc(datetime.now(timezone.utc))))
            self._audit(db, job_id, 'legacy_resolved'); db.commit()

    def _set_paused(self, paused):
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("INSERT INTO settings(key,value) VALUES('paused',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", ('1' if paused else '0',))
            self._audit(db, None, 'paused' if paused else 'resumed'); db.commit()

    def pause(self): self._set_paused(True)
    def resume(self): self._set_paused(False)


def import_legacy_json_queue(json_path: Path, queue: PublishQueue) -> int:
    """Validate fully before backing up and atomically importing legacy records."""
    path = Path(json_path)
    raw = path.read_bytes()
    data = json.loads(raw.decode('utf-8'))
    if not isinstance(data, dict) or not isinstance(data.get('shorts'), list):
        raise ValueError('invalid legacy queue')
    records = data['shorts']
    ids = set()
    for record in records:
        if (not isinstance(record, dict) or not isinstance(record.get('id'), str)
                or not record['id'] or not isinstance(record.get('status'), str)
                or record['id'] in ids):
            raise ValueError('invalid legacy record')
        remote = record.get('youtube_video_id') or record.get('video_id')
        if remote is not None and not isinstance(remote, str):
            raise ValueError('invalid remote ID')
        if record.get('publish_at_utc'):
            _utc(datetime.fromisoformat(record['publish_at_utc']))
        if not isinstance(record.get('tags', []), list):
            raise ValueError('invalid tags')
        ids.add(record['id'])
    backup = path.with_name(path.name + '.bak')
    if not backup.exists():
        fd, temp_name = tempfile.mkstemp(prefix='.' + backup.name + '.', dir=path.parent)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            if hashlib.sha256(Path(temp_name).read_bytes()).digest() != hashlib.sha256(raw).digest():
                raise OSError('backup verification failed')
            # Atomic no-clobber publication: unlike replace, link cannot overwrite
            # a backup created concurrently by another importer.
            try:
                os.link(temp_name, backup)
            except FileExistsError:
                pass
        finally:
            os.unlink(temp_name)
    with queue._connect() as db:
        db.execute('BEGIN IMMEDIATE')
        added = 0
        for record in records:
            serialized = json.dumps(record)
            inserted = db.execute('INSERT OR IGNORE INTO legacy_records(id,data) VALUES(?,?)', (record['id'], serialized)).rowcount
            if not inserted:
                continue
            added += 1
            key = 'legacy:' + record['id']
            remote = record.get('youtube_video_id') or record.get('video_id')
            if remote is not None and not isinstance(remote, str):
                raise ValueError('invalid remote ID')
            db.execute('INSERT INTO jobs(job_id,channel,video_path,video_sha256,title,description,tags,publish_at_utc,approval_hash,state,youtube_video_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                       (key, str(record.get('channel') or 'legacy'), str(record.get('video_path') or ''), str(record.get('video_sha256') or ''), str(record.get('title') or ''), str(record.get('description') or ''), json.dumps(record.get('tags') or []), _utc(datetime.fromisoformat(record['publish_at_utc'])) if record.get('publish_at_utc') else _utc(datetime.now(timezone.utc)), '', 'UNCERTAIN', remote))
            queue._audit(db, key, 'legacy_import_blocked')
        db.commit()
    return added
