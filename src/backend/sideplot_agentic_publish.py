"""Phase 6 bridge from a hash-bound Phase 5 approval to Sideplot publishing.

This module is additive only. It verifies that the quality approval is bound to
the exact ``master.mp4`` bytes, checks the execution gates, and then delegates
to the existing scheduler. Metadata, locked state, duplicate protection,
uncertainty recovery and the upload itself all remain owned by
``backend.sideplot_youtube_schedule.schedule_video``. Dry run is the default and
never touches a token or the network.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Callable

from backend.publish_state import default_publish_db
from backend.sideplot_youtube_schedule import (
    DEFAULT_CATEGORY_ID,
    DEFAULT_STATE_PATH,
    DEFAULT_TOKEN_PATH,
    ScheduleError,
    UploadUncertainError,
    _resolve_folder,
    check_master_file,
    schedule_video,
    sha256_file,
)
from intelligence.services.quality import MAX_QUALITY_APPROVAL_BYTES, verify_quality_approval

MODE_ENV = "SIDEPLOT_MODE"
ENABLE_ENV = "SIDEPLOT_AGENTIC_PUBLISH_ENABLED"
AGENTIC_MODE = "agentic"
ENABLED_VALUE = "1"


class PublishRefused(Exception):
    """Refusal raised before the uploader is ever called."""


def _missing_gates(*, execute: bool, environ: Mapping[str, str]) -> list[str]:
    """Return the required gates that are not satisfied for a real upload."""
    missing: list[str] = []
    if not execute:
        missing.append("--execute")
    if str(environ.get(MODE_ENV, "")).strip().lower() != AGENTIC_MODE:
        missing.append(f"{MODE_ENV}={AGENTIC_MODE}")
    if str(environ.get(ENABLE_ENV, "")).strip() != ENABLED_VALUE:
        missing.append(f"{ENABLE_ENV}={ENABLED_VALUE}")
    return missing


def verify_master_approval(approval_path: str | Path, folder: str | Path) -> dict:
    """Verify the approval's integrity and its exact binding to master.mp4.

    ``verify_quality_approval`` checks the schema, status, named hashes and the
    record's own SHA-256 (so tampering or a stale record is rejected). Binding
    is exact: the current master hash must be one of the approved artifact
    hashes, whatever name the reviewer gave it (e.g. ``master``).
    """
    master = check_master_file(Path(folder) / "master.mp4")
    master_hash = sha256_file(master)
    path = Path(approval_path)
    try:
        with path.open("rb") as handle:
            payload = handle.read(MAX_QUALITY_APPROVAL_BYTES + 1)
    except OSError as exc:
        raise PublishRefused(f"quality approval is missing or unreadable: {path}") from exc
    if len(payload) > MAX_QUALITY_APPROVAL_BYTES:
        raise PublishRefused("quality approval is oversized")
    try:
        raw = json.loads(payload)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise PublishRefused(f"quality approval is missing or unreadable: {path}") from exc
    if not isinstance(raw, Mapping) or not isinstance(raw.get("artifact_hashes"), Mapping):
        raise PublishRefused("quality approval has no named artifact hashes")
    try:
        record = verify_quality_approval(path, dict(raw["artifact_hashes"]))
    except (ValueError, OSError) as exc:
        raise PublishRefused(f"quality approval refused: {exc}") from exc
    approved_hashes = set(record["artifact_hashes"].values())
    reviewed_assets = {"master.mp4": master_hash}
    for filename in ("cover.jpg", "metadata.txt"):
        asset = Path(folder) / filename
        if not asset.is_file():
            raise PublishRefused(f"quality approval asset is missing: {asset}")
        reviewed_assets[filename] = sha256_file(asset)
    if not set(reviewed_assets.values()).issubset(approved_hashes):
        raise PublishRefused(
            "quality approval is not bound to the exact master.mp4, cover.jpg, "
            "and metadata.txt bytes in this folder"
        )
    return record


def publish(
    folder_arg: str | Path,
    work_report: str | Path,
    approval_path: str | Path,
    *,
    execute: bool = False,
    publish_at: str | None = None,
    cover: bool = False,
    expect_channel: str = "Sideplot",
    expect_channel_id: str | None = None,
    category_id: str = DEFAULT_CATEGORY_ID,
    state_file: Path = DEFAULT_STATE_PATH,
    queue_db: Path | None = None,
    token_file: Path = DEFAULT_TOKEN_PATH,
    videos_root: Path | None = None,
    environ: Mapping[str, str] | None = None,
    scheduler: Callable[..., dict] | None = None,
) -> dict:
    """Preflight a Video_N folder and hand it to the existing scheduler.

    ``execute=False`` (the default) is a dry run. A real upload requires all
    three gates: the ``--execute`` flag, ``SIDEPLOT_MODE=agentic`` and
    ``SIDEPLOT_AGENTIC_PUBLISH_ENABLED=1``. Approval and gate failures refuse
    before ``schedule_video`` is called.
    """
    env = os.environ if environ is None else environ
    folder = _resolve_folder(str(folder_arg), Path(videos_root) if videos_root else None)
    verify_master_approval(approval_path, folder)

    if execute:
        missing = _missing_gates(execute=True, environ=env)
        if missing:
            raise PublishRefused(
                "execution refused; required gates missing: " + ", ".join(missing)
            )

    runner = scheduler if scheduler is not None else schedule_video
    return runner(
        str(folder),
        publish_at,
        Path(work_report),
        execute=execute,
        cover=cover,
        expect_channel=expect_channel,
        expect_channel_id=expect_channel_id,
        category_id=category_id,
        state_file=Path(state_file),
        # Always the shared queue: `publish_cli pause` stops this lane and slots come from SQLite.
        queue_db=Path(queue_db) if queue_db else default_publish_db(),
        token_file=Path(token_file),
        videos_root=Path(videos_root) if videos_root else None,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="sideplot_agentic_publish",
        description=(
            "Verify a hash-bound Phase 5 quality approval against master.mp4 and "
            "hand a rendered Sideplot Video_N folder to the existing scheduler. "
            "Dry run is the default; real execution also requires "
            "SIDEPLOT_MODE=agentic and SIDEPLOT_AGENTIC_PUBLISH_ENABLED=1."
        ),
    )
    parser.add_argument("folder", help="Video_N folder path, or a bare Video_N name with --videos-root")
    parser.add_argument("--work-report", type=Path, required=True, help="build/work report JSON with QA evidence (validated by the scheduler)")
    parser.add_argument("--quality-approval", type=Path, required=True, help="Phase 5 quality_approval/v1 JSON bound to the master SHA-256")
    parser.add_argument("--execute", action="store_true", help="actually publish; requires both environment gates as well")
    parser.add_argument("--publish-at", help="optional RFC 3339 timestamp with explicit offset; omit to let the scheduler claim the next free slot")
    parser.add_argument("--cover", action="store_true", help="after upload, best-effort set cover.jpg as the custom thumbnail")
    parser.add_argument("--expect-channel", default="Sideplot", help="expected Brand channel title (passed through to the scheduler)")
    parser.add_argument("--expect-channel-id", default=None, help="expected Brand channel id (passed through)")
    parser.add_argument("--category-id", default=DEFAULT_CATEGORY_ID, help="YouTube category id (passed through)")
    parser.add_argument("--state-file", type=Path, default=DEFAULT_STATE_PATH, help="durable state file (owned by the scheduler)")
    parser.add_argument("--queue-db", type=Path, default=None, help="shared publish queue (default: YT_PUBLISH_DB or src/backend/queue_state.sqlite3)")
    parser.add_argument("--token-file", type=Path, default=DEFAULT_TOKEN_PATH, help="schedule token file (used only when executing)")
    parser.add_argument("--videos-root", type=Path, default=None, help="root used to resolve a bare Video_N folder name")
    args = parser.parse_args(argv)

    try:
        publish(
            args.folder,
            args.work_report,
            args.quality_approval,
            execute=args.execute,
            publish_at=args.publish_at,
            cover=args.cover,
            expect_channel=args.expect_channel,
            expect_channel_id=args.expect_channel_id,
            category_id=args.category_id,
            state_file=Path(args.state_file),
            queue_db=args.queue_db,
            token_file=Path(args.token_file),
            videos_root=Path(args.videos_root) if args.videos_root else None,
        )
    except PublishRefused as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 1
    except UploadUncertainError as exc:
        print(f"\nUPLOAD OUTCOME UNKNOWN - manual recovery required.\n{exc}", file=sys.stderr)
        print("State file was left fail-closed; do NOT retry the upload.", file=sys.stderr)
        return 2
    except ScheduleError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted. If the upload was in flight, the state file fails closed.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
