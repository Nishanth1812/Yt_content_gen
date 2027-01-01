import json
from pathlib import Path
from datetime import datetime
from typing import Optional, List

from backend.publish_queue import PublishQueue, PublishJobSpec, REENQUEUE_FORBIDDEN, REENQUEUE_IDEMPOTENT, import_legacy_json_queue
from backend.publish_state import default_publish_db


class QueueManager:
    def __init__(self, state_file: str = None, queue_db=None):
        self.state_file = Path(state_file or Path(__file__).parent / 'queue_state.json')
        # An explicit state_file keeps its sibling .sqlite3 (tests, tools); otherwise the one shared DB.
        db_path = queue_db or (self.state_file.with_suffix('.sqlite3') if state_file else default_publish_db())
        self.queue = PublishQueue(db_path)
        if self.state_file.exists():
            import_legacy_json_queue(self.state_file, self.queue)

    def _load_state(self):
        with self.queue._connect() as db:
            rows = db.execute('SELECT data FROM legacy_records ORDER BY rowid').fetchall()
        return {'shorts': [json.loads(row[0]) for row in rows]}

    @property
    def state(self):
        return self._load_state()

    def _reload(self):
        return self._load_state()

    @staticmethod
    def _adapter_fields_match(short_data: dict, stored: dict) -> bool:
        keys = ('channel', 'video_path', 'video_sha256', 'title', 'description', 'publish_at_utc', 'approval_hash')
        for key in keys:
            if short_data.get(key) != stored.get(key):
                return False
        if list(short_data.get('tags', ())) != list(stored.get('tags', ())):
            return False
        return True

    def add_short(self, short_data: dict) -> str:
        required = ('id', 'channel', 'video_path', 'video_sha256', 'title', 'publish_at_utc', 'approval_hash', 'run_dir')
        if any(not short_data.get(key) for key in required):
            raise ValueError('publishing requires media, schedule, QA and approval evidence')
        short_id = short_data['id']
        with self.queue._connect() as db:
            row = db.execute('SELECT data FROM legacy_records WHERE id=?', (short_id,)).fetchone()
        if row:
            stored = json.loads(row[0])
            if not self._adapter_fields_match(short_data, stored):
                raise ValueError('short id conflicts with existing adapter record')
            job_id = stored.get('job_id', f'legacy:{short_id}')
            try:
                job = self.queue.get(job_id)
            except KeyError:
                pass
            else:
                if job.state.value in REENQUEUE_FORBIDDEN:
                    raise ValueError(f'cannot re-enqueue short in terminal state {job.state.value}')
                if job.state.value in REENQUEUE_IDEMPOTENT:
                    return short_id
        spec = PublishJobSpec(short_data['channel'], Path(short_data['video_path']), short_data['video_sha256'], short_data['title'], short_data.get('description', ''), tuple(short_data.get('tags', ())), datetime.fromisoformat(short_data['publish_at_utc']), short_data['approval_hash'], Path(short_data['thumbnail_path']) if short_data.get('thumbnail_path') else None)
        record = dict(short_data, status='approved', created_at=datetime.now().isoformat())
        self.queue.enqueue(
            spec, Path(short_data['run_dir']), adapter_record=(record['id'], json.dumps(record)),
            enforce_active_media=short_data.get('channel') == 'shorts',
        )
        return record['id']

    def get_short(self, short_id: str) -> Optional[dict]:
        with self.queue._connect() as db:
            row = db.execute('SELECT data FROM legacy_records WHERE id=?', (short_id,)).fetchone()
        return self._with_durable_status(json.loads(row[0])) if row else None

    def _with_durable_status(self, short: dict) -> dict:
        """Project the current durable queue state onto the legacy adapter view."""
        job_id = short.get('job_id', 'legacy:' + short['id'])
        try:
            job = self.queue.get(job_id)
            state = job.state.value
        except KeyError:
            return short
        status = {
            'QUEUED': 'approved', 'CLAIMED': 'uploading', 'UPLOADING': 'uploading',
            'UNCERTAIN': 'uncertain', 'SCHEDULED': 'scheduled', 'FAILED': 'failed',
            'CANCELLED': 'cancelled',
        }[state]
        if state == 'CANCELLED' and short.get('status') == 'rejected':
            status = 'rejected'
        return dict(short, status=status)

    def get_all_shorts(self, status_filter: Optional[str] = None) -> List[dict]:
        shorts = [self._with_durable_status(s) for s in self._load_state()['shorts']]
        return [s for s in shorts if s['status'] == status_filter] if status_filter else shorts

    def get_scheduled_shorts(self) -> List[dict]:
        return sorted((s for s in self.get_all_shorts() if s['status'] in ['approved', 'scheduled'] and self.queue.get(s.get('job_id', 'legacy:' + s['id'])).state.value == 'QUEUED'), key=lambda x: x.get('scheduled_upload_time', ''))

    def update_short_status(self, short_id: str, status: str, **kwargs):
        with self.queue._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT data FROM legacy_records WHERE id=?', (short_id,)).fetchone()
            if not row:
                return False
            short = json.loads(row[0])
            job_id = short.get('job_id', 'legacy:' + short_id)
            job = db.execute('SELECT state FROM jobs WHERE job_id=?', (job_id,)).fetchone()
            if not job:
                raise ValueError('record has no publishing job')
            if status in ('rejected', 'cancelled') and job['state'] in ('QUEUED', 'FAILED'):
                db.execute("UPDATE jobs SET state='CANCELLED' WHERE job_id=?", (job_id,))
                self.queue._audit(db, job_id, 'adapter_cancelled')
            elif status != short.get('status'):
                raise ValueError('status transition requires publishing queue claim or owner reconciliation')
            short.update(kwargs); short['status'] = status
            db.execute('UPDATE legacy_records SET data=? WHERE id=?', (json.dumps(short), short_id))
            db.commit()
        return True

    def get_stats(self) -> dict:
        shorts = self.get_all_shorts(); counts = {}
        for short in shorts:
            status = short['status']; counts[status] = counts.get(status, 0) + 1
        return {'total_shorts': len(shorts), 'by_status': counts}
