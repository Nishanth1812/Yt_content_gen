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


class PublishQueue:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        with self._connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0, 1):
                raise ValueError('unsupported queue schema')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS jobs (job_id TEXT PRIMARY KEY, channel TEXT NOT NULL, video_path TEXT NOT NULL, video_sha256 TEXT NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL, tags TEXT NOT NULL, publish_at_utc TEXT NOT NULL, approval_hash TEXT NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, youtube_video_id TEXT, claim_token TEXT, lease_until TEXT, next_attempt TEXT);
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS receipts (job_id TEXT PRIMARY KEY, youtube_video_id TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS reconciliations (job_id TEXT NOT NULL, outcome TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS audit_events (id INTEGER PRIMARY KEY, job_id TEXT, event TEXT NOT NULL, created_at TEXT NOT NULL);
                PRAGMA user_version=1;
            ''')

    def _connect(self):
        db = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        return db

    def _audit(self, db, job_id, event):
        db.execute('INSERT INTO audit_events(job_id,event,created_at) VALUES(?,?,?)', (job_id, event, _utc(datetime.now(timezone.utc))))

    def enqueue(self, job_spec, run_dir):
        digest = _stream_sha256(job_spec.video_path)
        if digest != job_spec.video_sha256 or not job_spec.approval_hash:
            raise ValueError('media or approval binding digest mismatch; human approval authority is deferred')
        instant = _utc(job_spec.publish_at_utc)
        # The identity contract uses delimiter-free concatenation.
        key = hashlib.sha256((job_spec.channel + digest + instant).encode('utf-8')).hexdigest()
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            existing = db.execute('SELECT channel,video_sha256,approval_hash FROM jobs WHERE job_id=?', (key,)).fetchone()
            if existing:
                if existing['channel'] != job_spec.channel or existing['video_sha256'] != digest:
                    raise ValueError('existing identity differs from channel or media')
                if existing['approval_hash'] != job_spec.approval_hash:
                    raise ValueError('approval binding digest changed; human approval authority is deferred')
                db.commit(); return key
            report = require_publishable(run_dir)
            admitted = require_admission(run_dir, job_spec.video_path)
            if report != admitted or report.lane != job_spec.channel:
                raise ValueError('QA report lane or identity mismatch')
            if job_spec.approval_hash != approval_digest(job_spec, report):
                raise ValueError('approval digest mismatch: binding only, not human authentication; human approval authority is deferred')
            db.execute('INSERT INTO jobs(job_id,channel,video_path,video_sha256,title,description,tags,publish_at_utc,approval_hash,state) VALUES(?,?,?,?,?,?,?,?,?,?)', (key, job_spec.channel, str(job_spec.video_path), digest, job_spec.title, job_spec.description, json.dumps(job_spec.tags), instant, job_spec.approval_hash, UploadState.QUEUED.value))
            self._audit(db, key, 'enqueued'); db.commit()
        return key

    def get(self, job_id):
        with self._connect() as db:
            row = db.execute('SELECT * FROM jobs WHERE job_id=?', (job_id,)).fetchone()
        if row is None: raise KeyError(job_id)
        return PublishJob(row['job_id'], row['channel'], Path(row['video_path']), row['video_sha256'], row['title'], row['description'], tuple(json.loads(row['tags'])), datetime.fromisoformat(row['publish_at_utc']), UploadState(row['state']), row['attempts'], row['youtube_video_id'], row['claim_token'])

    def claim_next(self, now_utc, worker_id):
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
            row = None if paused and paused[0] == '1' else db.execute("SELECT job_id FROM jobs WHERE state='QUEUED' AND (next_attempt IS NULL OR next_attempt<=?) ORDER BY rowid LIMIT 1", (now,)).fetchone()
            if row:
                token = uuid.uuid4().hex
                db.execute("UPDATE jobs SET state='CLAIMED',claim_token=?,lease_until=?,attempts=attempts+1 WHERE job_id=?", (token, _utc(now_utc + timedelta(minutes=10)), row['job_id']))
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

    def reconcile(self, job_id, outcome, youtube_video_id, note):
        if not note or not note.strip() or outcome not in ('uploaded', 'not_uploaded') or (outcome == 'uploaded' and not youtube_video_id) or (outcome == 'not_uploaded' and youtube_video_id): raise ValueError('outcome, note and uploaded ID required')
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM jobs WHERE job_id=?', (job_id,)).fetchone()
            if not row or row['state'] != 'UNCERTAIN': raise ValueError('job is not uncertain')
            if row['youtube_video_id'] and (outcome != 'uploaded' or row['youtube_video_id'] != youtube_video_id): raise ValueError('receipt conflicts with reconciliation')
            db.execute('UPDATE jobs SET state=?,youtube_video_id=?,claim_token=NULL,lease_until=NULL,next_attempt=NULL WHERE job_id=?', ('SCHEDULED' if outcome == 'uploaded' else 'QUEUED', youtube_video_id if outcome == 'uploaded' else None, job_id))
            db.execute('INSERT INTO reconciliations VALUES(?,?,?,?)', (job_id, outcome, note, _utc(datetime.now(timezone.utc))))
            self._audit(db, job_id, 'reconciled_' + outcome); db.commit()

    def _set_paused(self, paused):
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("INSERT INTO settings(key,value) VALUES('paused',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", ('1' if paused else '0',))
            self._audit(db, None, 'paused' if paused else 'resumed'); db.commit()

    def pause(self): self._set_paused(True)
    def resume(self): self._set_paused(False)
