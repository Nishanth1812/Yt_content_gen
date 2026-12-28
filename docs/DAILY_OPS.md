# Daily operations

`scripts/daily_publish.py` keeps a 3-7 day runway of scheduled uploads without
anyone at the keyboard. It runs once a day from Windows Task Scheduler.

## What a run does

Under a **global single-flight lock** (`<db dir>/daily_publish.lock`, OS-level, released by the
kernel if the process dies; a second run exits with code 3):

1. Preflight: ffmpeg/ffprobe (`src/core/ffmpeg.py`), free disk (`YT_MIN_FREE_GB`, default 10), legacy-state
   import, `VACUUM INTO` backup of the publish DB (`<db dir>/backups/`, newest 14 kept), OAuth preflight
   (token refresh + a 1-unit `channels.list`).
2. Per channel: count future QUEUED/SCHEDULED jobs. Below `--runway-min` (3) it generates the shortfall up
   to `--runway-target` (5), capped at 5 uploads/day (10,000 quota units / ~1,700 per upload+thumbnail).
3. Each video is a `run_pipeline.py` subprocess with `--qa-attempts 3` (a QA block is retried with a
   fresh run, seed and topic) and a wall-clock watchdog (`--video-timeout-min`, default 90) that kills the
   whole process tree. Two failed generations in a row stop the channel.
4. Drain `Scheduler.process_publish_queue_once` until idle / quota / auth block.
5. Optional intelligence steps, never fatal (recorded under `status.json` `extras`): `pipeline.sideplot_niche_research.run_daily()`
   (no-op unless `SIDEPLOT_NICHE_QUERIES` is set) and `scripts.analytics_snapshot.run()` (skips live analytics when there is no token).
6. Write `output/daily/status.json` and send the daily heartbeat (or the problems).

`--dry-run` prints the plan only (no generation, no DB writes, no network). `--channel shorts` limits the
channels (repeatable). Exit code: 0 healthy, 1 problems (see `status.json`), 3 another run is active.

Channels: `shorts` (PlotFlicks, `run_pipeline.py`) is built in. Other lanes plug in with
`YT_GEN_CMD_<CHANNEL>` (shell-quoted command that produces and enqueues one video).

## Install (Windows Task Scheduler)

The repo never registers the task for you. From an elevated PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_daily_task.ps1 -At 09:00 -WhatIf   # preview
powershell -ExecutionPolicy Bypass -File scripts\install_daily_task.ps1 -At 09:00
```

It prompts for your Windows password so the task runs **whether or not you are logged on**
(`StartWhenAvailable`, wake-to-run, `IgnoreNew` for overlapping starts, 8 h limit). Test with
`Start-ScheduledTask -TaskName YtContentGenDaily`; remove with `Unregister-ScheduledTask`.

## YouTube OAuth: required one-time setup

* The Google Cloud OAuth **consent screen must be "In production"**. In *Testing* mode refresh tokens
  expire after **7 days** and every daily run would start failing (the run alerts `oauth_failure`).
* Authorize once interactively: `.venv-impl\Scripts\python.exe -c "from backend.youtube_uploader import get_youtube_credentials as g; g()"`
  (token `~/.youtube_token.json`; Sideplot keeps its own token via its `--auth`).
  Scheduled runs set `YT_NON_INTERACTIVE=1`: they never open a browser; a missing/revoked token fails
  fast, defers the job for an hour (no attempt burned, claims blocked) and alerts.
* Tokens granted only `youtube.upload` cannot call `channels.list`/`videos.list`; the preflight then
  reports `scope_limited` (not a failure). For `publish_cli reconcile --auto` add the read scope when
  authorizing: `YT_OAUTH_EXTRA_SCOPES=https://www.googleapis.com/auth/youtube.readonly`.

## Environment

| Variable | Purpose |
|---|---|
| `YT_PUBLISH_DB` | The one shared SQLite store (default `src/backend/queue_state.sqlite3`) for every lane and CLI |
| `YT_DAILY_RUN` | `1` = set by `daily_publish.py` for its children |
| `YT_NON_INTERACTIVE` | `1` = never prompt/open a browser (set by `daily_publish.py`) |
| `YT_ENABLE_QUEUE` | `1` = `run_pipeline.py` enqueues finished shorts (set by `daily_publish.py`) |
| `YT_QA_ATTEMPTS` | default `--qa-attempts` for a bare `run_pipeline.py` (1) |
| `YT_RUNWAY_MIN` / `YT_RUNWAY_TARGET` / `YT_MAX_UPLOADS_PER_DAY` | runway policy (3 / 5 / 5) |
| `YT_VIDEO_TIMEOUT_MIN`, `YT_MIN_FREE_GB`, `YT_STATUS_DIR` | watchdog, disk floor, status.json dir |
| `YT_SCHEDULE_CONFIG` | JSON slot policy (timezone, window, per-day quota per channel) |
| `YT_GEN_CMD_<CHANNEL>` | generator command for a non-shorts lane |
| `FFMPEG_BINARY` | ffmpeg path or its bin dir (else PATH, else the WinGet install) |
| `OPENROUTER_MODEL` (malformed ids are ignored with a stderr warning) (+ `_FALLBACK_MODEL`, `_2`, `_3`) | default `google/gemini-2.5-flash`; free routes remain fallbacks |
| `AI_BREAKER_THRESHOLD` / `AI_BREAKER_COOLDOWN_SECONDS` | per-model circuit breaker (3 failures / 300 s) |
| `AI_DAILY_SPEND_CAP_USD`, `AI_SPEND_FILE` | optional spend cap; at the cap only `:free` routes are used |
| `DISCORD_WEBHOOK_URL`, `TELEGRAM_BOT_TOKEN`+`TELEGRAM_CHAT_ID`, `NTFY_URL` | alert targets (all optional; none set = silent) |

## Alerts (`src/core/notify.py`)

Never raises, 5 s timeout. Fired on: QA retries exhausted, UNCERTAIN or FAILED publish job, quota hit,
OAuth failure, runway < 2 days, low disk, queue admission failure, generator timeout, plus a daily
success heartbeat.

## Publish state and recovery

* One SQLite DB. `publish_cli pause` stops **every** lane (V2 worker, Sideplot, the daily run).
  Slot occupancy is read from SQLite only. Legacy JSON state (`src/backend/queue_state.json`,
  `~/.sideplot_youtube_schedule_state.json`) and the old
  `~/.publish_queue.sqlite3` are imported once, read-only, never deleted (`publish_cli migrate`).
* Quota exhausted: the job is requeued after the next Pacific midnight (+5 min), claims are blocked until
  then and `quota_hit` is sent. Nothing needs doing.
* Past `publishAt`: caught before any request, re-slotted to the next free slot (approval digest
  re-bound from the run's QA report); if that evidence is gone the job FAILS closed.
* Thumbnails are a separate step (`thumbnails.set`, 50 units) retried independently of the video;
  `jobs.thumbnail_state` is `pending` / `done` / `failed` (5 tries). The video is never re-uploaded.
* UNCERTAIN: `publish_cli reconcile --auto` confirms only an **exact unique** match (title, private,
  publishAt) against the channel's recent uploads; everything else still needs the manual procedure in
  [publishing-recovery.md](publishing-recovery.md).
* Backups: `publish_cli backup` (also run daily). Restore by stopping workers and copying a snapshot over
  the DB. Schema v2 is additive; an older app cannot open a v2 DB, so roll back the app, not the DB.

## Housekeeping

* `python scripts/prune_work_dirs.py --root <work root>` lists work folders of published runs older than
  14 days (dry run). `--apply` deletes. Finished exports (`Final Videos`, `C:/Yt_Videos`) are never matched.
* `src/backend/upload_logs` is rotated (60 days / 500 files) after each upload and each daily run.
* CI runs `pytest -m windows` on `windows-latest` in addition to the Linux suite.
