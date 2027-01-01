import json
import threading
from datetime import datetime, timedelta
from pathlib import Path


class Scheduler:
    def __init__(self, queue_manager, config_file: str = None):
        self.queue_manager = queue_manager
        self._pause_lock = threading.RLock()
        self._processing_lock = threading.Lock()
        self._in_flight = None
        if config_file is None:
            config_file = str(Path(__file__).parent / "scheduler_config.json")
        self.config_file = Path(config_file)
        self.config = self._load_config()
    
    def _load_config(self) -> dict:
        if self.config_file.exists():
            with open(self.config_file, 'r') as f:
                return json.load(f)
        
        default_config = {
            'max_uploads_per_day': 3,
            'posting_window_start': 10,
            'posting_window_end': 22,
            'minimum_gap_hours': 4,
            'paused': False
        }
        self._save_config(default_config)
        return default_config
    
    def _save_config(self, config: dict = None):
        if config is None:
            config = self.config
        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.config_file, 'w') as f:
            json.dump(config, f, indent=2)
    
    def schedule_next_slot(self, short: dict) -> str:
        scheduled_shorts = self.queue_manager.get_scheduled_shorts()
        
        if scheduled_shorts:
            last_upload = max(
                scheduled_shorts,
                key=lambda x: x.get('scheduled_upload_time', '')
            )
            last_time = datetime.fromisoformat(last_upload['scheduled_upload_time'])
            next_time = last_time + timedelta(hours=self.config['minimum_gap_hours'])
        else:
            now = datetime.now()
            start_hour = self.config['posting_window_start']
            next_time = now.replace(hour=start_hour, minute=0, second=0, microsecond=0)
            if next_time <= now:
                next_time += timedelta(days=1)
        
        # Clamp into posting window, pushing to the next day if needed.
        # Loop so that a pushed day that is itself full moves forward again.
        for _ in range(14):  # safety bound (won't need more than ~2 weeks)
            if next_time.hour < self.config['posting_window_start']:
                next_time = next_time.replace(hour=self.config['posting_window_start'], minute=0, second=0, microsecond=0)
            elif next_time.hour >= self.config['posting_window_end']:
                next_time += timedelta(days=1)
                next_time = next_time.replace(hour=self.config['posting_window_start'], minute=0, second=0, microsecond=0)
            
            uploads_on_day = self._count_uploads_on_day(next_time.date())
            if uploads_on_day >= self.config['max_uploads_per_day']:
                next_time += timedelta(days=1)
                next_time = next_time.replace(hour=self.config['posting_window_start'], minute=0, second=0, microsecond=0)
            else:
                break
        
        return next_time.isoformat()
    
    def _count_uploads_on_day(self, target_date) -> int:
        scheduled_shorts = self.queue_manager.get_scheduled_shorts()
        count = 0
        for short in scheduled_shorts:
            upload_time = datetime.fromisoformat(short.get('scheduled_upload_time', '')).date()
            if upload_time == target_date:
                count += 1
        return count
    
    def process_pending_uploads(self):
        """Process once; return busy if another processor is running."""
        if not self._processing_lock.acquire(blocking=False):
            return "busy"
        try:
            return self._process_pending_uploads()
        finally:
            self._processing_lock.release()

    def _process_pending_uploads(self):
        with self._pause_lock:
            if self.is_paused():
                return "paused"
        durable_queue = getattr(self.queue_manager, 'queue', self.queue_manager)
        if hasattr(durable_queue, 'claim_next'):
            return self.process_publish_queue_once()
        scheduled_shorts = self.queue_manager.get_scheduled_shorts()
        now = datetime.now()
        
        for short in scheduled_shorts:
            # Both 'approved' (waiting for its slot) and 'scheduled' are due;
            # there is no separate transition step between them.
            if short['status'] not in ('approved', 'scheduled'):
                continue
            
            upload_time = datetime.fromisoformat(short['scheduled_upload_time'])
            if upload_time <= now:
                with self._pause_lock:
                    if self.is_paused():
                        return "paused"
                    self._in_flight = short['id']
                try:
                    self._upload_short(short)
                finally:
                    with self._pause_lock:
                        self._in_flight = None
    
    def _upload_short(self, short: dict):
        from backend.youtube_uploader import upload_to_youtube
        
        try:
            success = upload_to_youtube(short)
            if success:
                self.queue_manager.update_short_status(
                    short['id'],
                    'uploaded',
                    uploaded_at=datetime.now().isoformat()
                )
            else:
                self.queue_manager.update_short_status(
                    short['id'],
                    'failed',
                    error='Upload failed'
                )
        except Exception as e:
            self.queue_manager.update_short_status(
                short['id'],
                'failed',
                error=str(e)
            )
    
    def pause_uploads(self):
        """Stop after the current claimed item; return whether one is in flight."""
        with self._pause_lock:
            durable_queue = getattr(self.queue_manager, 'queue', self.queue_manager)
            if hasattr(durable_queue, 'pause'):
                durable_queue.pause()
            self.config['paused'] = True
            self._save_config()
            return self._in_flight is not None
    
    def resume_uploads(self):
        with self._pause_lock:
            durable_queue = getattr(self.queue_manager, 'queue', self.queue_manager)
            if hasattr(durable_queue, 'resume'):
                durable_queue.resume()
            self.config['paused'] = False
            self._save_config()

    def is_paused(self) -> bool:
        durable_queue = getattr(self.queue_manager, 'queue', self.queue_manager)
        if hasattr(durable_queue, 'is_paused'):
            return durable_queue.is_paused()
        return self.config.get('paused', False)
    
    def get_upload_status(self) -> dict:
        return {
            'paused': self.is_paused(),
            'max_uploads_per_day': self.config['max_uploads_per_day'],
            'posting_window': f"{self.config['posting_window_start']}:00-{self.config['posting_window_end']}:00"
        }

    def process_publish_queue_once(self, uploader=None, worker_id='scheduler', now_utc=None, channel=None, thumbnailer=None):
        """Claim and process one durable publish job, failing closed on uncertainty.

        Returns scheduled | retry | failed | uncertain | quota | auth | paused | blocked | idle.
        """
        from datetime import timezone
        from backend.youtube_uploader import upload_to_youtube

        queue = getattr(self.queue_manager, 'queue', self.queue_manager)
        if not hasattr(queue, 'claim_next'):
            raise TypeError('queue manager must expose a durable PublishQueue')
        if queue.is_paused():
            return 'paused'
        if uploader is None:
            uploader = upload_to_youtube
        now_utc = now_utc or datetime.now(timezone.utc)
        job = queue.claim_next(now_utc, worker_id, channel=channel)
        if job is None:
            self.retry_pending_thumbnails(queue, thumbnailer, channel=channel, now_utc=now_utc)
            return 'blocked' if queue.blocked_until() else 'idle'
        with self._pause_lock:
            self._in_flight = job.job_id
        try:
            return self._finish_claimed_job(queue, job, uploader, now_utc=now_utc, thumbnailer=thumbnailer)
        finally:
            with self._pause_lock:
                self._in_flight = None

    @staticmethod
    def _alert(event, message, level='error'):
        try:
            from core.notify import notify
            notify(event, message, level=level)
        except Exception:
            pass

    def retry_pending_thumbnails(self, queue, thumbnailer=None, *, channel=None, now_utc=None, max_per_pass=2):
        """Retry the cover step of already-scheduled jobs; never re-uploads a video."""
        if queue.is_paused() or queue.blocked_until():
            return 0
        done = 0
        for job_id in queue.pending_thumbnails(channel=channel, now_utc=now_utc)[:max_per_pass]:
            done += self._apply_thumbnail(queue, job_id, thumbnailer, now_utc=now_utc)
        return done

    def _apply_thumbnail(self, queue, job_id, thumbnailer=None, now_utc=None):
        """thumbnails.set as its own step (50 quota units); a failure only marks the cover pending."""
        try:
            if queue.is_paused() or queue.blocked_until():
                return 0
            job = queue.get(job_id)
            if not job.thumbnail_path or job.thumbnail_state == 'done' or not job.youtube_video_id:
                return 0
            if thumbnailer is None:
                from backend.youtube_uploader import set_thumbnail as thumbnailer
            thumbnailer(job.youtube_video_id, job.thumbnail_path, expected_sha256=job.thumbnail_sha256)
            queue.record_thumbnail(job_id, True, now_utc=now_utc)
            return 1
        except Exception as exc:
            try:
                queue.record_thumbnail(job_id, False, f'{type(exc).__name__}: {exc}', now_utc=now_utc)
            except Exception:
                pass
            return 0

    def _finish_claimed_job(self, queue, job, uploader, now_utc=None, thumbnailer=None):
        from datetime import timezone
        from backend.publish_queue import UploadState
        from backend.retry_policy import PreRequestNetworkError, classify_error, next_quota_reset
        from backend.youtube_uploader import CredentialsUnavailable, PastPublishTime, UploadOutcomeUncertain
        now_utc = now_utc or datetime.now(timezone.utc)
        if queue.is_paused():
            queue.release_claim(job.job_id, job.claim_token)
            return 'paused'
        try:
            queue.mark_uploading(job.job_id, job.claim_token)
        except ValueError:
            if queue.is_paused():
                queue.release_claim(job.job_id, job.claim_token)
                return 'paused'
            raise

        def receipt(remote_id):
            queue.record_receipt(job.job_id, remote_id, job.claim_token)

        payload = {
            'id': job.job_id,
            'titles': [job.title],
            'description': job.description,
            'tags': list(job.tags),
            'video_path': str(job.video_path),
            'scheduled_upload_time': job.publish_at_utc.isoformat(),
            '_heartbeat': lambda: queue.heartbeat(job.job_id, job.claim_token),
        }
        if job.thumbnail_path:
            payload.update(thumbnail_path=str(job.thumbnail_path), thumbnail_sha256=job.thumbnail_sha256,
                           thumbnail_deferred=True)  # applied below as its own retryable step
        def uncertain(reason):
            self._alert('publish_uncertain', f'{job.title[:60]} ({job.job_id[:12]}): {reason[:200]}; reconcile before replay')
            return 'uncertain'

        try:
            outcome = uploader(payload, receipt_callback=receipt)
            if outcome is False:
                queue.mark_pre_request_failure(job.job_id, 'upload unavailable before request', job.claim_token)
                state = queue.get(job.job_id).state
                if state != UploadState.QUEUED:
                    self._alert('publish_failed', f'{job.title[:60]}: upload unavailable after retries')
                return 'retry' if state == UploadState.QUEUED else 'failed'
            if queue.get(job.job_id).youtube_video_id is None:
                queue.mark_uncertain(job.job_id, 'upload completed without receipt', job.claim_token)
                return uncertain('upload completed without receipt')
            queue.mark_scheduled(job.job_id, queue.get(job.job_id).youtube_video_id,
                                 'private', job.publish_at_utc, job.claim_token)
            self._apply_thumbnail(queue, job.job_id, thumbnailer, now_utc=now_utc)
            return 'scheduled'
        except CredentialsUnavailable as exc:
            # No request was made. Wait for the owner to re-authorize instead of burning retries.
            queue.defer_before_request(job.job_id, job.claim_token, now_utc + timedelta(hours=1),
                                       f'oauth: {exc}', block_all=True)
            return 'auth'
        except PreRequestNetworkError as exc:
            queue.mark_pre_request_failure(job.job_id, str(exc), job.claim_token)
            return 'retry' if queue.get(job.job_id).state == UploadState.QUEUED else 'failed'
        except PastPublishTime as exc:
            # Raised before any request: move to the next free slot (new approval digest) and requeue.
            try:
                from backend.publish_state import reslot_job
                reslot_job(queue, job, now_utc)
                return 'reslotted'
            except Exception as reslot_error:  # no slot or QA evidence gone: fail closed
                queue.mark_upload_rejected(job.job_id, job.claim_token)
                self._alert('publish_failed', f'{job.title[:60]}: publish time passed and re-slot failed ({reslot_error})')
                return 'failed'
        except UploadOutcomeUncertain as exc:
            if exc.video_id and not queue.get(job.job_id).youtube_video_id:
                receipt(exc.video_id)
            current = queue.get(job.job_id)
            if current.state == UploadState.UPLOADING:
                queue.mark_uncertain(job.job_id, str(exc), job.claim_token)
            return uncertain(str(exc))
        except Exception as exc:
            classification = classify_error(exc)
            if classification == 'fatal':
                queue.mark_upload_rejected(job.job_id, job.claim_token)
                self._alert('publish_failed', f'{job.title[:60]}: rejected by YouTube ({type(exc).__name__})')
                return 'failed'
            if classification == 'retryable':
                queue.mark_pre_request_failure(job.job_id, str(exc), job.claim_token)
                return 'retry'
            current = queue.get(job.job_id)
            if classification == 'quota' and current.state == UploadState.UPLOADING and not current.youtube_video_id:
                # Quota is refused at session start, so nothing exists remotely: retry after the reset.
                reset = next_quota_reset(now_utc)
                queue.defer_before_request(job.job_id, job.claim_token, reset, 'quotaExceeded', block_all=True)
                self._alert('quota_hit', f'YouTube quota exhausted; uploads resume after {reset.isoformat()}')
                return 'quota'
            if current.state == UploadState.UPLOADING:
                queue.mark_uncertain(job.job_id, str(exc), job.claim_token)
            return uncertain(str(exc))
