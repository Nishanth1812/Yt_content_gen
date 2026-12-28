# Publishing queue operations

The owner CLI controls the same SQLite queue used by the publisher worker. Use
`--db` when the worker is configured with a non-default database; the default
is `src/backend/queue_state.sqlite3`, and `YT_PUBLISH_DB` can set that path. Every
lane (V2 worker, Sideplot, the daily run) uses this one database, so
`pause` stops all of them; see [DAILY_OPS.md](DAILY_OPS.md).

```sh
python -m backend.publish_cli --db src/backend/queue_state.sqlite3 status
python -m backend.publish_cli --db src/backend/queue_state.sqlite3 pause
python -m backend.publish_cli --db src/backend/queue_state.sqlite3 resume
```

`pause` is durable across processes. Pause before maintenance or recovery and
stop publisher workers before changing queue state. `resume` permits workers
to claim eligible jobs again; it does not start a worker.

## Uncertain uploads

A job in `UNCERTAIN` means the worker cannot prove whether YouTube accepted the
upload. The queue does not retry it automatically. Before reconciling:

1. Pause the queue and stop every publisher worker using this database.
2. Back up the SQLite database and its `-wal`/`-shm` files together, or use
   SQLite's online backup API. Keep the original and any legacy JSON backup.
3. Inspect YouTube Studio and the authorized channel. Search for the expected
   title and upload time, then check the video ID, privacy and scheduled publish
   time. If the outcome remains unclear, leave the job `UNCERTAIN` and seek
   further evidence; do not guess.
4. Record an owner note stating what was checked. For a confirmed upload, the
   ID is required. For a confirmed absence, provide no ID.

```sh
python -m backend.publish_cli --db src/backend/queue_state.sqlite3 status
python -m backend.publish_cli --db src/backend/queue_state.sqlite3 reconcile JOB_ID \
  --outcome uploaded --youtube-video-id YOUTUBE_ID \
  --note "Verified in YouTube Studio: private, scheduled for the expected UTC time"
```

When `--outcome uploaded` is selected, reconciliation records the supplied ID
and sets the job to `SCHEDULED`; it relies on the owner to verify the remote
privacy and schedule against the job shown by `status`. For a confirmed absence,
`not_uploaded` returns the job to `QUEUED`, so the worker may upload it after the
queue is resumed:

```sh
python -m backend.publish_cli --db src/backend/queue_state.sqlite3 reconcile JOB_ID \
  --outcome not_uploaded --note "Searched the authorized channel; no matching upload found"
```

`reconcile --auto` (needs a token with the `youtube.readonly` scope) matches UNCERTAIN jobs
against the channel's recent uploads and confirms only an exact, unique match on title,
private visibility and publishAt; anything else stays UNCERTAIN for the steps above.
Releasing a lane ledger row (`lane:*` job ids) with `--outcome not_uploaded` cancels it so its
IST day is free again.

Reconciliation requires an explicit outcome and nonblank note. It only accepts
jobs currently in `UNCERTAIN`. An existing receipt ID must agree with an
`uploaded` outcome. A reconciliation note is an audit record, not an identity
check or cryptographic owner signature. The queue's approval hash binds media,
QA evidence and publishing metadata; it does not prove who approved it.

## Migration and rollback

Migrate a legacy JSON queue with `QueueManager`'s one-time import path. The
import creates a `.bak` next to the JSON file before importing. Imported jobs
without usable approval evidence remain blocked in `UNCERTAIN`; inspect each in
YouTube Studio and reconcile it as the owner. Do not replay ambiguous entries.

Quota exhaustion is handled automatically: the job is requeued after the next Pacific
midnight and claims are blocked until then (`quota_hit` alert). Check the YouTube API
quota reset and errors first if it persists. Pausing the queue is only needed for manual work. Resume once the quota window recovers;
normal bounded retry policy handles only jobs known not to have started an
upload. `UNCERTAIN` jobs still require manual reconciliation.

To roll back a worker or application release, stop workers and preserve the
SQLite database, WAL files, and migration backup. Do not replace the live queue
with an older JSON snapshot or enqueue its records again: doing so can replay an
upload whose remote outcome is unknown. Restore the compatible application
version against the same SQLite state, inspect uncertain jobs, then resume.
