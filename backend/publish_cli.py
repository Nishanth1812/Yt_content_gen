"""Owner controls for inspecting and recovering the durable publish queue.

Run with ``python -m backend.publish_cli --help``. Reconciliation is an
explicit operator action; uncertain jobs are never retried automatically.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

from datetime import datetime

from backend.publish_queue import PublishQueue
from backend.publish_state import DEFAULT_DB, backup_db, default_publish_db, migrate_legacy_state


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='Inspect and control the durable publishing queue.')
    parser.add_argument(
        '--db',
        type=Path,
        default=default_publish_db(),
        help=f'SQLite queue database (default: YT_PUBLISH_DB or {DEFAULT_DB})',
    )
    commands = parser.add_subparsers(dest='command', required=True)

    def add_command(name: str, help_text: str):
        command = commands.add_parser(name, help=help_text)
        command.add_argument('--db', type=Path, default=argparse.SUPPRESS, help='SQLite queue database')
        return command

    status = add_command('status', 'show durable pause state and queued jobs')
    status.add_argument('--job-id', help='show one job by ID')

    reconcile = add_command('reconcile', 'resolve UNCERTAIN jobs after checking YouTube')
    reconcile.add_argument('job_id', nargs='?')
    reconcile.add_argument('--outcome', choices=('uploaded', 'not_uploaded'))
    reconcile.add_argument('--youtube-video-id', help='required when --outcome uploaded')
    reconcile.add_argument('--note', help='record what was checked and the result')
    reconcile.add_argument('--auto', action='store_true',
                           help='match UNCERTAIN jobs against the channel\'s uploads; only an exact, unique '
                                'match (title, private, publishAt) is confirmed. Needs the readonly scope.')
    backup = add_command('backup', 'consistent SQLite snapshot (VACUUM INTO), keeping the newest 14')
    backup.add_argument('--dest', type=Path, help='backup directory (default: <db dir>/backups)')
    add_command('migrate', 'one-shot import of legacy queue/lane state (read-only on the old files)')

    add_command('pause', 'persistently stop new upload claims')
    add_command('resume', 'allow new upload claims')
    return parser


def _status(queue: PublishQueue, job_id: str | None) -> int:
    with queue._connect() as db:
        if job_id:
            rows = db.execute(
                'SELECT job_id,channel,state,publish_at_utc,youtube_video_id,attempts '
                'FROM jobs WHERE job_id=? ORDER BY rowid',
                (job_id,),
            ).fetchall()
        else:
            rows = db.execute(
                'SELECT job_id,channel,state,publish_at_utc,youtube_video_id,attempts '
                'FROM jobs ORDER BY rowid'
            ).fetchall()
    if job_id and not rows:
        print(f'Unknown job: {job_id}', file=sys.stderr)
        return 2
    print(f'paused: {"yes" if queue.is_paused() else "no"}')
    if not rows:
        print('No publishing jobs.')
        return 0
    print('JOB_ID\tCHANNEL\tSTATE\tPUBLISH_AT_UTC\tYOUTUBE_VIDEO_ID\tATTEMPTS')
    for row in rows:
        print('\t'.join(str(row[key] if row[key] is not None else '-') for key in (
            'job_id', 'channel', 'state', 'publish_at_utc', 'youtube_video_id', 'attempts'
        )))
    return 0


def match_upload(job, uploads) -> str | None:
    """YouTube id of the single upload that is exactly this job's, else None (never guess)."""
    hits = []
    for item in uploads:
        try:
            same_time = item.get('publish_at') and (
                datetime.fromisoformat(item['publish_at'].replace('Z', '+00:00')) == job.publish_at_utc)
        except ValueError:
            same_time = False
        if item.get('title') == job.title and item.get('privacy') == 'private' and same_time:
            hits.append(item['id'])
    return hits[0] if len(hits) == 1 else None


def _auto_reconcile(queue: PublishQueue, youtube_factory, job_id=None) -> int:
    from backend.youtube_uploader import fetch_recent_uploads
    with queue._connect() as db:
        ids = [r[0] for r in db.execute("SELECT job_id FROM jobs WHERE state='UNCERTAIN'" + (' AND job_id=?' if job_id else ''), (job_id,) if job_id else ())]
    if not ids:
        print('No UNCERTAIN jobs.')
        return 0
    uploads = fetch_recent_uploads(youtube_factory())
    confirmed = 0
    for jid in ids:
        video_id = match_upload(queue.get(jid), uploads)
        if video_id:
            queue.reconcile(jid, 'uploaded', video_id, f'auto: exact title+private+publishAt match with {video_id} on the authorized channel')
            print(f'Reconciled {jid}: uploaded as {video_id}.')
            confirmed += 1
        else:
            print(f'{jid}: no unique exact match; left UNCERTAIN (check YouTube Studio).')
    return confirmed


def main(argv: list[str] | None = None, youtube_factory=None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == 'reconcile' and args.auto:
        pass
    elif args.command == 'reconcile':
        if not args.job_id or not args.outcome or not args.note:
            parser.error('job_id, --outcome and --note are required (or use --auto)')
        if not args.note.strip():
            parser.error('--note must not be blank')
        if args.outcome == 'uploaded' and not args.youtube_video_id:
            parser.error('--youtube-video-id is required for --outcome uploaded')
        if args.outcome == 'not_uploaded' and args.youtube_video_id:
            parser.error('--youtube-video-id cannot be used for --outcome not_uploaded')
    queue = PublishQueue(args.db)
    try:
        if args.command == 'status':
            return _status(queue, args.job_id)
        if args.command == 'pause':
            queue.pause()
            print(f'Publishing paused in {args.db}.')
            return 0
        if args.command == 'resume':
            queue.resume()
            print(f'Publishing resumed in {args.db}.')
            return 0
        if args.command == 'backup':
            print(f'Backup written: {backup_db(args.db, args.dest or args.db.parent / "backups")}')
            return 0
        if args.command == 'migrate':
            print(f'Imported: {migrate_legacy_state(queue)}')
            return 0
        if args.command == 'reconcile' and args.auto:
            if youtube_factory is None:
                from backend.youtube_uploader import build_service as youtube_factory
            _auto_reconcile(queue, youtube_factory, args.job_id)
            return 0
        if args.command == 'reconcile':
            queue.reconcile(args.job_id, args.outcome, args.youtube_video_id, args.note)
            print(f'Reconciled {args.job_id}: {args.outcome}.')
            return 0
    except (KeyError, ValueError, OSError, sqlite3.Error, RuntimeError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 2
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
