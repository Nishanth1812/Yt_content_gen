# P3 Durable Publishing Queue Implementation Plan

> For agentic workers: use superpowers:subagent-driven-development or superpowers:executing-plans; steps use - [ ] checkboxes.

**Goal:** Deliver crash-safe, operator-controlled scheduling for all channels.
**Architecture:** Replace JSON delivery state with transactional SQLite while retaining existing entry points as adapters. Schedule in channel-local windows, persist UTC instants, and require owner reconciliation of uncertain remote outcomes.
**Tech Stack:** Python, SQLite WAL, zoneinfo, pytest.
**Spec:** `docs/superpowers/specs/2026-12-02-v2-overhaul-design.md`.

## Global Constraints

- Owner alone commits and tags; agents never commit, reset, checkout, stash or delete tracked files; do not touch finished runs.
- Linux verification: `python -m pytest -q -m "not ffmpeg and not windows and not network"`. Windows uses `.venv-impl/Scripts/python.exe`; ffmpeg PATH prefix: `export PATH="/c/Users/Devab/AppData/Local/Microsoft/WinGet/Packages/Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe/ffmpeg-7.1.1-full_build/bin:$PATH"`.
- Preserve `FRUIT_ARCHETYPE_BANKS`, run-unique surreal beds, wrong-fruit/colour/caption/frozen checks, and exports under `<output_root>/<Channel>/` containing only `master.mp4`, `cover.jpg`, `metadata.txt`.
- Follow `docs/SIDEPLOT_STYLE.md`; preserve explicit Sideplot review and separation of production from upload.
- Stage migrations with backup; rollback stops workers, retains database and backup, and prohibits replay until reconciled.
- At most three parallel agents; P3 effort high; never share a file between parallel tasks.

## Review Focus

- Duplicate media copied to another folder returns its existing channel-scoped job (Task 1).
- Expired claim after upload intent remains uncertain, never automatically requeued (Task 1).
- DST gaps and folds reject local times rather than choosing an instant (Task 2).
- A remote ID survives log or thumbnail failure (Tasks 1 and 5).
- Corrupt legacy JSON stops import without changing the database or backup (Task 3).

---
## Tasks

### Task 1: Transactional queue
**Files:** Create `backend/publish_queue.py`; Test `tests/test_publish_queue.py`.
**Parallel group:** A. **Effort:** high.
**Interfaces:** Consumes `pipeline.qa.gates.require_publishable(run_dir: Path) -> QaReport` (P1). Produces `UploadState(str, Enum)` with QUEUED, CLAIMED, UPLOADING, UNCERTAIN, SCHEDULED, FAILED, CANCELLED; frozen `PublishJob(job_id: str, channel: str, video_path: Path, video_sha256: str, title: str, description: str, tags: tuple[str, ...], publish_at_utc: datetime, state: UploadState, attempts: int, youtube_video_id: str | None)`; `PublishJobSpec` with the corresponding immutable input fields and approval hash; `PublishQueue(db_path: Path)` with `enqueue(job_spec: PublishJobSpec, run_dir: Path) -> str`, `claim_next(now_utc: datetime, worker_id: str) -> PublishJob | None`, `mark_uploading(job_id) -> None`, `mark_scheduled(job_id, youtube_video_id: str, privacy: str, publish_at_utc: datetime) -> None`, `mark_uncertain(job_id, reason: str) -> None`, `reconcile(job_id, outcome: Literal['uploaded','not_uploaded'], youtube_video_id: str | None, note: str) -> None`, `mark_failed(job_id, error: str, retryable: bool) -> None`.
- [ ] Write tests `test_duplicate_copied_file_same_job`, `test_multiprocess_claim_once`, `test_crash_after_intent_uncertain`, `test_id_persisted_before_thumbnail`, `test_paused_claim_none`, `test_invalid_transition_rejected`, `test_reconcile_requires_note_and_id`: assert respective same ID, one claim, UNCERTAIN, retained ID, None, exception, exception. Assert missing/changed QA or media fails enqueue and all timestamps are aware UTC.
- [ ] Run `python -m pytest tests/test_publish_queue.py -q`; expect FAIL.
- [ ] Implement SQLite WAL, schema version, transaction per transition, audit events and durable pause. Enqueue calls QA first, verifies file hash and approval identity, and uses SHA-256 of channel + video_sha256 + publish_at_utc ISO as unique idempotency key. Planner's call: reject changed approval on an existing identity; no duplicate override in this phase. Use atomic claim and lease; expired CLAIMED without intent can be reclaimed, expired UPLOADING becomes UNCERTAIN. Persist remote ID immediately in a separate transactional receipt method before verification; SCHEDULED requires matching private privacy and UTC publish instant. UNCERTAIN exits only via owner reconciliation; uploaded requires ID, not_uploaded requeues with recorded note. Retryable failures use bounded attempts and persisted next-attempt time; nonretryable failures remain FAILED. Never accept stale worker transitions.
- [ ] Run the same command; expect PASS.
- [ ] Checkpoint: `git diff --stat`, list changed files; owner commits.

### Task 2: Scheduling policy
**Files:** Create `backend/schedule_policy.py`; Test `tests/test_schedule_policy.py`.
**Parallel group:** A. **Effort:** high.
**Interfaces:** Produces config-driven `CHANNEL_TIMEZONES: dict[str, str]`, `class AmbiguousLocalTime(ValueError)`, `class NoSlotAvailable(Exception)`, `next_slot(channel: str, after_utc: datetime, taken: Iterable[datetime]) -> datetime`.
- [ ] Write `test_dst_gap_and_fold_rejected`, `test_naive_rejected`, `test_overdue_never_past`, `test_full_horizon_raises`, `test_channel_quota_isolated`; assert both ambiguous and nonexistent wall times raise AmbiguousLocalTime, naive inputs raise ValueError, result is later than after_utc, full horizon raises NoSlotAvailable, and other-channel bookings do not consume quota.
- [ ] Run `python -m pytest tests/test_schedule_policy.py -q`; expect FAIL.
- [ ] Implement configured channel zone, local windows and per-channel daily quota; caller supplies only that channel's taken aware instants. Planner's call: 14-day horizon, reject missing channel configuration, compare and return UTC-aware instants; never return a full day or past slot.
- [ ] Run the same command; expect PASS.
- [ ] Checkpoint: `git diff --stat`, list changed files; owner commits.

### Task 3: Legacy queue import and adapter
**Files:** Modify `backend/queue_manager.py:8`; Test `tests/test_publish_migration.py`.
**Parallel group:** B, after Task 1. **Effort:** high.
**Interfaces:** Consumes Task 1 queue; produces `import_legacy_json_queue(json_path: Path, queue: PublishQueue) -> int` in `backend/publish_queue.py` (implemented sequentially after Task 1; Task 3 owns that file during this task), and compatible `QueueManager` methods.
- [ ] Write `test_backup_and_idempotent_import`, `test_corrupt_json_fails_closed`, `test_legacy_uncertain_not_replayed`: assert original backup remains byte-identical, second import adds zero, corrupt JSON raises without mutation, ambiguous legacy entries remain UNCERTAIN.
- [ ] Run `python -m pytest tests/test_publish_migration.py -q`; expect FAIL.
- [ ] Implement one-time backup before migration, schema validation and transactional import; retain legacy records and remote IDs, require owner reconciliation for ambiguous records, surface all storage errors. Route legacy reads and updates to SQLite; do not silently serve stale snapshots. Planner's call: missing approval evidence imports as blocked UNCERTAIN, never uploadable until explicitly resolved and reapproved.
- [ ] Run the same command; expect PASS.
- [ ] Checkpoint: `git diff --stat`, list changed files; owner commits.

### Task 4: Retry classification
**Files:** Create `backend/retry_policy.py`; Test `tests/test_retry_policy.py`.
**Parallel group:** B. **Effort:** high.
**Interfaces:** Produces `classify_error(exc: BaseException) -> Literal['retryable','fatal','quota','uncertain']`.
- [ ] Write `test_pre_request_network_retryable`, `test_post_request_network_uncertain`, `test_unknown_5xx_uncertain`, `test_quota_and_fatal`: assert respective classifications exactly.
- [ ] Run `python -m pytest tests/test_retry_policy.py -q`; expect FAIL.
- [ ] Classify request-started network failures and unknown-outcome 5xx as uncertain, quota separately, known pre-request transient failures retryable, and validation/auth errors fatal. Planner's call: three attempts, exponential 60s/120s backoff; quota waits for operator resume, never blind retry.
- [ ] Run the same command; expect PASS.
- [ ] Checkpoint: `git diff --stat`, list changed files; owner commits.

### Task 5: Upload receipt and scheduler integration
**Files:** Modify `backend/youtube_uploader.py:130`, `backend/scheduler.py:36`; Test `tests/test_publish_worker.py`.
**Parallel group:** C, after Tasks 1, 2, 4. **Effort:** high.
**Interfaces:** Consumes queue, scheduling and retry interfaces above; retains existing `Scheduler.process_pending_uploads()` and uploader entry points.
- [ ] Write `test_crash_at_upload_boundaries_never_duplicates`, `test_id_survives_logging_failure`, `test_pause_between_claim_and_upload`, `test_retry_exhaustion`, `test_remote_status_mismatch_uncertain`; assert no second API call, ID retained, no upload, FAILED after three attempts, and UNCERTAIN respectively.
- [ ] Run `python -m pytest tests/test_publish_worker.py -q`; expect FAIL.
- [ ] Replace JSON polling with atomic claims; recheck DB pause before persisted upload intent and remote request. Save ID immediately on response before logging, verify private status and exact publish time per P1, and mark uncertain on unknown outcomes. Apply classified bounded retries and channel-filtered slot selection; preserve P1 independent QA checks.
- [ ] Run the same command; expect PASS.
- [ ] Checkpoint: `git diff --stat`, list changed files; owner commits.

### Task 6: Sideplot delivery adapter
**Files:** Modify `backend/sideplot_youtube_schedule.py:526`, `:908`; Test `tests/test_sideplot_publish_queue.py`.
**Parallel group:** C, after Tasks 1 and 3. **Effort:** high.
**Interfaces:** Consumes queue and receipt methods from Task 1; retains `schedule_video` and reviewed-master verification; `pipeline/sideplot_upload.py:493` remains packaging only.
- [ ] Write `test_copy_same_master_no_second_upload`, `test_thumbnail_failure_preserves_id`, `test_review_required`, `test_production_does_not_upload`; assert same job, durable ID and separate failed thumbnail result, review rejection, and no network call.
- [ ] Run `python -m pytest tests/test_sideplot_publish_queue.py -q`; expect FAIL.
- [ ] Route explicit Sideplot scheduling through the shared queue, preserve channel verification, approved master hash and P1 response verification. Persist receipt immediately before optional thumbnail, track thumbnail outcome separately; legacy uncertain records require owner reconciliation.
- [ ] Run the same command; expect PASS.
- [ ] Checkpoint: `git diff --stat`, list changed files; owner commits.

### Task 7: Owner controls and recovery guide
**Files:** Create `backend/publish_cli.py`, `docs/publishing-recovery.md`; Test `tests/test_publish_cli.py`.
**Parallel group:** C, after Task 3. **Effort:** high.
**Interfaces:** Consumes Task 1 queue; produces `python -m backend.publish_cli {status,reconcile,pause,resume}`.
- [ ] Write `test_pause_persists_across_processes`, `test_reconcile_requires_explicit_outcome_and_note`, `test_status_shows_uncertain_and_id`: assert persisted pause, rejection of missing evidence, and displayed state/ID.
- [ ] Run `python -m pytest tests/test_publish_cli.py -q`; expect FAIL.
- [ ] Implement owner CLI with DB path, explicit reconciliation outcome, ID for uploaded and required note; document verifying YouTube before reconciliation, backup, worker stop, migration, quota recovery and rollback without replay. Restrict reconciliation to this owner-facing CLI; no automatic retry from UNCERTAIN.
- [ ] Run the same command; expect PASS.
- [ ] Checkpoint: `git diff --stat`, list changed files; owner commits.

## Phase exit checklist

- [ ] Multiprocess claim and crash-injection tests prove no automatic duplicate; uncertainty requires owner reconciliation.
- [ ] Known IDs survive log and thumbnail failures; privacy and UTC schedule verified.
- [ ] DST, pause, channel quota, capacity and bounded retry tests pass.
- [ ] Legacy queue backed up, migrated once and ambiguous entries reconciled by owner before replay.
- [ ] Existing Sideplot review and packaging separation and P1 QA gates remain enforced.
- [ ] Offline CI command in Global Constraints passes; owner validates Windows deployment.

## Finding coverage

| Tasks | Audit IDs |
|---|---|
| 1, 3, 5, 7 | SCH-01, SCH-02, SCH-13 |
| 2, 5 | SCH-06, SCH-11, SCH-12, SCH-14 |
| 1, 5, 6 | SCH-07, SCH-08, SCH-09 |
| 1, 4, 5, 7 | SCH-10 |
