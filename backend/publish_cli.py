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

from backend.publish_queue import PublishQueue


DEFAULT_DB = Path(__file__).with_name('queue_state.sqlite3')


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='Inspect and control the durable publishing queue.')
    parser.add_argument(
        '--db',
        type=Path,
        default=Path(os.environ.get('YT_PUBLISH_DB', DEFAULT_DB)),
        help=f'SQLite queue database (default: YT_PUBLISH_DB or {DEFAULT_DB})',
    )
    commands = parser.add_subparsers(dest='command', required=True)

    def add_command(name: str, help_text: str):
        command = commands.add_parser(name, help=help_text)
        command.add_argument('--db', type=Path, default=argparse.SUPPRESS, help='SQLite queue database')
        return command

    status = add_command('status', 'show durable pause state and queued jobs')
    status.add_argument('--job-id', help='show one job by ID')

    reconcile = add_command('reconcile', 'resolve one UNCERTAIN job after checking YouTube')
    reconcile.add_argument('job_id')
    reconcile.add_argument('--outcome', choices=('uploaded', 'not_uploaded'), required=True)
    reconcile.add_argument('--youtube-video-id', help='required when --outcome uploaded')
    reconcile.add_argument('--note', required=True, help='record what was checked and the result')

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


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == 'reconcile':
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
        if args.command == 'reconcile':
            queue.reconcile(args.job_id, args.outcome, args.youtube_video_id, args.note)
            print(f'Reconciled {args.job_id}: {args.outcome}.')
            return 0
    except (KeyError, ValueError, OSError, sqlite3.Error) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 2
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
