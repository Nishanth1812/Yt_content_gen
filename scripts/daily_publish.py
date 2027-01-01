"""Daily orchestrator: keep a 3-7 day runway of scheduled uploads, hands-free.

One run, under a global single-flight lock:
  preflight (ffmpeg, disk, DB backup, OAuth) -> count future jobs per channel ->
  generate only the shortfall (<= 5 uploads/day, QA auto-retry up to 3 attempts,
  per-video wall-clock watchdog) -> drain the publish queue until idle ->
  write status.json -> alert / heartbeat.

    python scripts/daily_publish.py --dry-run            # plan only, no writes, no network
    python scripts/daily_publish.py --channel shorts     # one channel
See docs/DAILY_OPS.md.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

QUOTA_UNITS_PER_DAY = 10_000
UNITS_PER_UPLOAD = 1_652 + 50  # videos.insert flow + thumbnails.set
HARD_MAX_PER_DAY = QUOTA_UNITS_PER_DAY // UNITS_PER_UPLOAD  # 5
# Channel -> generator argv. Other lanes plug in via YT_GEN_CMD_<CHANNEL> (shell-split).
DEFAULT_GENERATORS = {'shorts': [sys.executable, str(ROOT / 'run_pipeline.py'), '--qa-attempts', '3']}


def plan_shortfall(count: int, *, runway_min: int, target: int, max_per_day: int) -> int:
    """How many videos to make: nothing while the runway holds, else top up to ``target`` (capped)."""
    if count >= runway_min:
        return 0
    return max(0, min(target - count, min(max_per_day, HARD_MAX_PER_DAY)))


def kill_tree(proc: subprocess.Popen) -> None:
    if os.name == 'nt':
        subprocess.run(['taskkill', '/F', '/T', '/PID', str(proc.pid)], capture_output=True)
    else:
        proc.kill()


def run_with_watchdog(cmd, *, timeout_s: float, log_path: Path, env: dict) -> int:
    """Run one generator, killing its whole process tree after ``timeout_s``. Returns the exit code (124 = timeout)."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open('wb') as log:
        proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            return proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            proc.wait()
            return 124


def _notify(event, message, level='warning', *, enabled: bool = True):
    if not enabled:
        return
    try:
        from core.notify import notify
        notify(event, message, level=level)
    except Exception:
        pass


def disk_anchor(path: Path) -> Path | None:
    """First existing path used to measure free space for ``path`` (walks up; drive root on Windows)."""
    probe = Path(path).expanduser()
    if probe.is_file():
        probe = probe.parent
    while True:
        if probe.exists():
            return probe
        parent = probe.parent
        if parent == probe:
            break
        probe = parent
    if os.name == 'nt':
        drive = Path(path).expanduser().drive
        if drive:
            root = Path(f'{drive}\\')
            return root if root.exists() else None
    return None


def generation_disk_check_paths(*, repo_root: Path, status_dir: Path, db_path: Path) -> list[Path]:
    """Configured/default roots whose drives must have room before spawning generators."""
    from core.paths import output_root

    content_root = Path(os.environ.get('CONTENT_ROOT', str(output_root() / 'Content'))).expanduser()
    sideplot_root = Path(os.environ.get('SIDEPLOT_ROOT', str(content_root / 'Sideplot'))).expanduser()
    return [
        repo_root,
        repo_root / 'output',
        status_dir,
        db_path.parent,
        output_root(),
        content_root,
        sideplot_root,
        content_root / 'Assets' / 'cache',
    ]


def evaluate_generation_disk(paths: list[Path], *, min_free_gb: float,
                              usage_fn=None) -> dict:
    """Min free GB across the drives touched by ``paths``; anchors missing dirs via :func:`disk_anchor`."""
    usage_fn = usage_fn or shutil.disk_usage
    by_drive: dict[str, tuple[float, str]] = {}
    missing: list[str] = []
    for raw in paths:
        anchor = disk_anchor(raw)
        if anchor is None:
            missing.append(str(raw))
            continue
        drive = anchor.drive if os.name == 'nt' and anchor.drive else str(anchor.anchor)
        free_gb = usage_fn(anchor).free / 1e9
        prev = by_drive.get(drive)
        if prev is None or free_gb < prev[0]:
            by_drive[drive] = (free_gb, str(anchor))
    if not by_drive:
        free_gb = 0.0
    else:
        free_gb = min(v[0] for v in by_drive.values())
    return {
        'free_gb': round(free_gb, 1),
        'low': free_gb < min_free_gb,
        'drives': {d: {'free_gb': round(v[0], 1), 'anchor': v[1]} for d, v in by_drive.items()},
        'missing': missing,
    }


def _write_status(path: Path, status: dict) -> None:
    from pipeline.artifacts import atomic_write_json
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, status)


def _generator_for(channel: str):
    override = os.environ.get(f'YT_GEN_CMD_{channel.upper()}')
    if override:
        import shlex
        return shlex.split(override, posix=(os.name != 'nt'))
    return DEFAULT_GENERATORS.get(channel)


def _job_counts(db_path, channels):
    from backend.publish_state import _rows
    rows = _rows(db_path, "SELECT channel,state,COUNT(*) n FROM jobs WHERE state IN ('UNCERTAIN','FAILED') GROUP BY channel,state")
    return {f'{r["channel"]}:{r["state"]}': r['n'] for r in rows if r['channel'] in channels}


def run_extras(status: dict) -> None:
    """Optional intelligence steps (niche research, analytics snapshot). Never fatal: failures only land in status.json."""
    steps = {}
    try:
        from pipeline.sideplot_niche_research import run_daily  # no-op unless SIDEPLOT_NICHE_QUERIES is set
        steps['niche_research'] = run_daily()
    except Exception as exc:
        steps['niche_research'] = {'status': 'error', 'error': f'{type(exc).__name__}: {exc}'[:300]}
    try:
        from scripts import analytics_snapshot
        steps['analytics'] = analytics_snapshot.run(report=analytics_snapshot._live_report())  # None report = no credentials
    except Exception as exc:
        steps['analytics'] = {'status': 'error', 'error': f'{type(exc).__name__}: {exc}'[:300]}
    status['extras'] = steps


def drain(scheduler, channel, *, cap: int) -> dict:
    """Process the queue until it reports idle (or a stop condition); returns outcome counts."""
    outcomes: dict[str, int] = {}
    for _ in range(cap * 3 + 5):
        result = scheduler.process_publish_queue_once(channel=channel)
        outcomes[result] = outcomes.get(result, 0) + 1
        if result in ('idle', 'paused', 'blocked', 'quota', 'auth'):
            break
        if outcomes.get('scheduled', 0) >= cap:
            break
    return outcomes


def main(argv=None, *, runner=run_with_watchdog, scheduler_factory=None, preflight_creds=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--dry-run', action='store_true', help='plan only: no generation, DB writes or network')
    parser.add_argument('--channel', action='append', help='queue channel to run (repeatable; default: shorts)')
    parser.add_argument('--runway-min', type=int, default=int(os.environ.get('YT_RUNWAY_MIN', 3)))
    parser.add_argument('--runway-target', type=int, default=int(os.environ.get('YT_RUNWAY_TARGET', 5)))
    parser.add_argument('--max-per-day', type=int, default=int(os.environ.get('YT_MAX_UPLOADS_PER_DAY', HARD_MAX_PER_DAY)))
    parser.add_argument('--video-timeout-min', type=float, default=float(os.environ.get('YT_VIDEO_TIMEOUT_MIN', 90)))
    parser.add_argument('--min-free-gb', type=float, default=float(os.environ.get('YT_MIN_FREE_GB', 10)))
    parser.add_argument('--status-dir', type=Path, default=Path(os.environ.get('YT_STATUS_DIR', ROOT / 'output' / 'daily')))
    args = parser.parse_args(argv)
    channels = args.channel or ['shorts']

    if not args.dry_run:
        os.environ.setdefault('PYTHONUNBUFFERED', '1')
        os.environ['YT_NON_INTERACTIVE'] = '1'  # a scheduled task must never wait on a browser
        os.environ['YT_ENABLE_QUEUE'] = '1'
        os.environ['YT_DAILY_RUN'] = '1'  # generator children already run under this run's lock
    from core.ffmpeg import bootstrap_path, preflight
    from core.run_lock import GlobalLockHeld, global_lock
    from backend.publish_state import backup_db, default_publish_db, migrate_legacy_state, runway

    bootstrap_path()
    db = default_publish_db()
    now = datetime.now(timezone.utc)
    status = {'started': now.isoformat(), 'dry_run': args.dry_run, 'db': str(db), 'channels': {}, 'problems': []}
    problems = status['problems']

    alerts = not args.dry_run
    try:
        with global_lock(db.parent / 'daily_publish.lock'):
            ffmpeg_ok = True
            try:
                preflight()
            except Exception as exc:
                ffmpeg_ok = False
                problems.append(f'ffmpeg: {exc}')
                _notify('preflight_failed', str(exc), 'error', enabled=alerts)
            disk = evaluate_generation_disk(
                generation_disk_check_paths(repo_root=ROOT, status_dir=args.status_dir, db_path=db),
                min_free_gb=args.min_free_gb,
            )
            status['free_gb'] = disk['free_gb']
            status['disk'] = disk
            low_disk = disk['low']
            if low_disk:
                problems.append(f'low disk: {disk["free_gb"]:.1f} GB free')
                _notify('low_disk', f'{disk["free_gb"]:.1f} GB free (< {args.min_free_gb} GB); skipping generation',
                        enabled=alerts)
            skip_generation = args.dry_run or not ffmpeg_ok or low_disk

            scheduler = None
            auth_ok = True
            if not args.dry_run:
                from backend.publish_queue import PublishQueue
                queue = PublishQueue(db)
                status['migrated'] = migrate_legacy_state(queue)
                try:
                    status['backup'] = str(backup_db(db, db.parent / 'backups'))
                except Exception as exc:
                    problems.append(f'db backup failed: {exc}')
                if scheduler_factory is None:
                    from backend.queue_manager import QueueManager
                    from backend.scheduler import Scheduler
                    scheduler = Scheduler(QueueManager(queue_db=db))
                else:
                    scheduler = scheduler_factory(db)
                if preflight_creds is None:
                    from backend.youtube_uploader import preflight_credentials as preflight_creds
                auth = preflight_creds()
                status['auth'] = auth
                auth_ok = bool(auth.get('ok'))
                if not auth_ok:
                    problems.append(f"oauth preflight failed: {auth.get('detail')}")

            for channel in channels:
                info = status['channels'][channel] = {}
                before = runway(db, channel, now)
                need = plan_shortfall(before['count'], runway_min=args.runway_min, target=args.runway_target,
                                      max_per_day=args.max_per_day)
                info.update(runway_before=before, planned=need, generated=0, failed=0)
                cmd = _generator_for(channel)
                if need and cmd is None:
                    problems.append(f'{channel}: runway low but no generator (set YT_GEN_CMD_{channel.upper()})')
                    need = 0
                if skip_generation:
                    if args.dry_run:
                        info['skipped'] = 'dry-run'
                    elif not ffmpeg_ok:
                        info['skipped'] = 'ffmpeg preflight'
                    else:
                        info['skipped'] = 'low disk'
                else:
                    failures = 0
                    for index in range(need):
                        log = ROOT / 'output' / 'daily' / 'logs' / f'{now:%Y%m%d}_{channel}_{index}.log'
                        started = time.monotonic()
                        code = runner(cmd, timeout_s=args.video_timeout_min * 60, log_path=log, env=dict(os.environ))
                        info.setdefault('runs', []).append({'exit': code, 'seconds': round(time.monotonic() - started), 'log': str(log)})
                        if code == 0:
                            info['generated'] += 1
                            continue
                        failures += 1
                        info['failed'] += 1
                        if code == 124:
                            _notify('video_timeout',
                                    f'{channel}: generator exceeded {args.video_timeout_min:.0f} min and was killed',
                                    'error', enabled=alerts)
                        if failures >= 2:  # stop burning API budget on a systemic failure
                            problems.append(f'{channel}: stopped after {failures} failed generations')
                            break
                if not args.dry_run and scheduler is not None and auth_ok:
                    info['drain'] = drain(scheduler, channel, cap=min(args.max_per_day, HARD_MAX_PER_DAY))
                if not args.dry_run:
                    after = runway(db, channel, datetime.now(timezone.utc))
                    info['runway_after'] = after
                    if after['days'] < 2:
                        problems.append(f"{channel}: runway {after['days']} days (< 2)")
                        _notify('runway_low',
                                f"{channel}: only {after['count']} scheduled, {after['days']} days of runway",
                                'error', enabled=alerts)

            if not args.dry_run:
                run_extras(status)
                status['attention'] = _job_counts(db, channels)  # UNCERTAIN/FAILED jobs need the owner
                try:
                    from backend.youtube_uploader import rotate_upload_logs
                    rotate_upload_logs(ROOT / 'src' / 'backend' / 'upload_logs')
                except Exception:
                    pass
    except GlobalLockHeld as exc:
        print(f'daily_publish: another run is active ({exc}); exiting', file=sys.stderr)
        return 3

    status['finished'] = datetime.now(timezone.utc).isoformat()
    status['ok'] = not problems and not status.get('attention')
    if not args.dry_run:
        _write_status(args.status_dir / 'status.json', status)
        if status['ok']:
            _notify('daily_heartbeat',
                    'ok: ' + ', '.join(f"{c} runway {v.get('runway_after', {}).get('days', '?')}d"
                                       for c, v in status['channels'].items()),
                    'info', enabled=alerts)
        else:
            _notify('daily_problems', '; '.join(problems) or f"jobs need attention: {status.get('attention')}",
                    'error', enabled=alerts)
    print(json.dumps(status, indent=2, default=str))
    return 0 if status['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
