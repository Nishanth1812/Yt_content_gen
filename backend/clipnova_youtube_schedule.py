"""Schedule one already-rendered ClipNova ``Video_N`` folder to YouTube.

This is the ClipNova counterpart of :mod:`backend.sideplot_youtube_schedule`.
It deliberately reuses that module's proven helpers (metadata parsing, the
fail-closed/atomic state machine, the upload call and response verification)
without changing any Sideplot behaviour. Only the parts that must differ for
ClipNova are implemented here:

* **Separate credential, token, scopes and state.** OAuth uses the client JSON
  the operator supplied for ClipNova (``--client-secret``); the resulting token
  is ``~/.clipnova_youtube_schedule_token.json`` and the durable state is
  ``~/.clipnova_youtube_schedule_state.json``. None of these paths are shared
  with Sideplot, and no client-JSON contents are ever read by this module or
  printed/logged. ClipNova also owns its SCOPES (including legacy
  ``youtube.force-ssl`` for ``videos.update``) and its own credential
  load/refresh/build path, so a Sideplot token never silently supplies the
  authorization for this channel.
* **Strict ClipNova channel guard.** Before any upload the authorized token
  must belong to a channel titled exactly ``Clip Nova`` (case-insensitive), or
  to the exact id given by ``--expect-channel-id``. A Sideplot token/channel
  is refused before ``videos.insert`` is called.
* **ClipNova QA.** The pipeline only exports a folder after its QA gate has
  passed, so a finished folder is QA-gated by construction. ``--work-report``
  is optional; when supplied it must still show a passed QA gate, and a
  ``master_sha256`` in that report is checked against the upload master. No QA
  evidence is fabricated and no Sideplot report layout is required.
* **Dry run by default.** Without ``--execute`` every local check runs and the
  plan is printed; no token, network, upload or schedule happens.

Usage::

    # One-time authorization with the supplied ClipNova client JSON:
    python backend/clipnova_youtube_schedule.py --auth

    # Dry run (local checks only), then real scheduling:
    python backend/clipnova_youtube_schedule.py "C:/Yt_Videos/ClipNova/Video_15" \
        --work-report "path/to/qa_report.json"
    python backend/clipnova_youtube_schedule.py Video_15 --publish-at \
        2026-11-27T18:30:00+05:30 --cover --execute
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from filelock import Timeout

from backend import sideplot_youtube_schedule as sideplot
from backend.sideplot_youtube_schedule import (
    ScheduleError,
    UploadUncertainError,
    _append_event,
    _atomic_write_json,
    _check_existing_record,
    _check_same_day_collision,
    _choose_daily_publish_at,
    _record_key,
    _resolve_folder,
    _state_lock,
    _utc_now_iso,
    _write_credentials_file,
    check_master_file,
    check_qa_evidence,
    clear_uncertain,
    format_publish_at,
    load_state,
    load_work_report,
    parse_metadata_txt,
    parse_publish_at,
    set_cover_thumbnail,
    sha256_file,
    upload_private_with_publish_at,
    validate_youtube_metadata,
    verify_insert_response,
)

#: Path supplied by the operator for this channel. Only the path is stored;
#: the JSON contents (client id/secret) are never read, copied or logged here.
CLIENT_SECRET_FILENAME = (
    "client_secret_805714020673-jims0e956ee8f72mohg0hv4fqiqremnh"
    ".apps.googleusercontent.com.json"
)
DEFAULT_CLIENT_SECRET = Path(__file__).resolve().parent.parent / CLIENT_SECRET_FILENAME

#: ClipNova-only scopes. ``youtube.force-ssl`` is the legacy full-access
#: bucket needed for ``videos.update`` (e.g. metadata fixes after upload);
#: the upload/readonly scopes cover the scheduling flow itself. Sideplot's
#: narrower tuple is deliberately not reused here.
SCOPES = (
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/youtube.force-ssl",
)

DEFAULT_TOKEN_PATH = Path.home() / ".clipnova_youtube_schedule_token.json"
DEFAULT_STATE_PATH = Path.home() / ".clipnova_youtube_schedule_state.json"

#: The authorized account returns this exact channel identity. The id is a
#: stronger guard than a mutable display title.
EXPECT_CHANNEL = "Clip Nova"
EXPECT_CHANNEL_ID = "UCV5jR6Wl_14S5BXn5AG7iCw"
DEFAULT_CATEGORY_ID = sideplot.DEFAULT_CATEGORY_ID
CLIPNOVA_VIDEOS_DIR_ENV = "CLIPNOVA_VIDEOS_DIR"

_AUTH_COMMAND = "python backend/clipnova_youtube_schedule.py --auth"

__all__ = [
    "CLIENT_SECRET_FILENAME",
    "DEFAULT_CATEGORY_ID",
    "DEFAULT_CLIENT_SECRET",
    "DEFAULT_STATE_PATH",
    "DEFAULT_TOKEN_PATH",
    "EXPECT_CHANNEL",
    "EXPECT_CHANNEL_ID",
    "SCOPES",
    "ScheduleError",
    "UploadUncertainError",
    "authorize",
    "build_youtube_service",
    "check_clipnova_qa",
    "clear_uncertain",
    "main",
    "schedule_video",
    "verify_clipnova_channel",
]


def _default_videos_root() -> Path:
    """ClipNova's finished-export root, with an explicit env override."""
    from core.config import PipelineConfig

    env = os.environ.get(CLIPNOVA_VIDEOS_DIR_ENV)
    if env:
        return Path(env).expanduser()
    return Path(PipelineConfig.clipnova_final_videos_dir).expanduser()


def authorize(token_file: Path, *, client_secret: Path = DEFAULT_CLIENT_SECRET) -> None:
    """One-time OAuth flow that writes the dedicated ClipNova token.

    The client JSON is passed to the library by path only; this function never
    opens, parses, copies or prints its contents.
    """
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as exc:
        raise ScheduleError(
            "google-auth-oauthlib is not installed; install the project requirements first"
        ) from exc

    secrets = Path(client_secret)
    if not secrets.is_file():
        raise ScheduleError(
            "ClipNova OAuth client JSON not found at the configured path; "
            "pass --client-secret pointing at the downloaded client file"
        )
    try:
        flow = InstalledAppFlow.from_client_secrets_file(str(secrets), list(SCOPES))
        creds = flow.run_local_server(
            port=8080,
            authorization_prompt_message="Please authorize the ClipNova scheduler: {url}",
            success_message="ClipNova schedule token saved. You can close this window.",
        )
    except OSError as exc:
        raise ScheduleError(
            f"OAuth authorization could not complete ({exc}); check the local "
            "redirect port (8080) and try again"
        ) from exc

    token_file = Path(token_file)
    try:
        _write_credentials_file(token_file, creds)
    except OSError as exc:
        raise ScheduleError(
            f"could not write the ClipNova schedule token to {token_file} ({exc}); "
            "check the path/permissions, then re-run --auth"
        ) from exc
    except (ValueError, TypeError) as exc:
        raise ScheduleError(
            "the authorized credentials could not be serialized "
            f"({type(exc).__name__}); no token was written, re-run --auth"
        ) from exc
    scope_labels = ", ".join(scope.rsplit("/", 1)[-1] for scope in SCOPES)
    print(f"ClipNova schedule token saved to {token_file} (scopes: {scope_labels}).")


def build_youtube_service(token_file: Path = DEFAULT_TOKEN_PATH):
    """Build an authorized service from the dedicated ClipNova token.

    Mirrors the Sideplot helper's load/refresh/atomic re-persist contract but
    uses ClipNova's SCOPES when loading and refreshing credentials, so the
    ``youtube.force-ssl`` grant is requested on every refresh. Operator-facing
    errors point at the ClipNova auth entry point. No token contents printed.
    """
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise ScheduleError(
            "google-api-python-client / google-auth are not installed; "
            "install the project requirements first"
        ) from exc

    token_file = Path(token_file)
    if not token_file.is_file():
        raise ScheduleError(
            f"ClipNova schedule token not found: {token_file}. Create it once with: "
            f"{_AUTH_COMMAND}"
        )
    try:
        creds = Credentials.from_authorized_user_file(str(token_file), list(SCOPES))
    except Exception as exc:
        raise ScheduleError(f"ClipNova schedule token at {token_file} could not be loaded") from exc

    if creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except Exception as exc:
            raise ScheduleError(
                f"ClipNova schedule token at {token_file} is expired and could not be "
                f"refreshed; re-authorize with: {_AUTH_COMMAND}"
            ) from exc
        try:
            _write_credentials_file(token_file, creds)
        except (OSError, ValueError, TypeError):
            # Non-fatal: the in-memory token is valid for this run. A later run
            # will simply refresh again if the refreshed token was not saved.
            pass

    if not creds.valid:
        raise ScheduleError(
            f"ClipNova schedule token at {token_file} is not valid; "
            f"re-authorize with: {_AUTH_COMMAND}"
        )
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def verify_clipnova_channel(
    youtube,
    expect_name: str = EXPECT_CHANNEL,
    expect_id: str | None = EXPECT_CHANNEL_ID,
) -> dict[str, str]:
    """Verify the token belongs to the authorized ClipNova channel.

    The exact (case-insensitive) title or exact id check is the shared
    Sideplot guard; only the error wording is rewritten for ClipNova so an
    operator is never told a Sideplot channel is acceptable.
    """
    try:
        channel = sideplot.verify_brand_channel(youtube, expect_name, expect_id)
    except ScheduleError as exc:
        message = str(exc).replace(
            "official Sideplot Brand channel", f"official {expect_name} channel"
        )
        raise ScheduleError(f"ClipNova channel guard: {message}") from exc
    return channel


def check_clipnova_qa(
    work_report: Path | None,
    master_sha256: str,
) -> list[str]:
    """Validate optional ClipNova QA evidence without inventing any.

    A finished ClipNova folder is only exported after the pipeline QA gate
    passed, so no report is required. When the caller supplies one it must
    show a passed QA gate; if that report names a ``master_sha256`` it must
    match the file about to be uploaded.
    """
    if work_report is None:
        return [
            "QA evidence: ClipNova export gate (QA passed before export); "
            "no work report supplied"
        ]
    report = load_work_report(Path(work_report))
    lines = check_qa_evidence(report)
    reported_hash = report.get("master_sha256")
    if reported_hash is not None and str(reported_hash).strip().lower() != master_sha256.lower():
        raise ScheduleError("work report master_sha256 does not match the upload master")
    return lines


def schedule_video(
    folder_arg: str,
    publish_at: str | None,
    work_report: Path | None = None,
    *,
    execute: bool = False,
    cover: bool = False,
    expect_channel: str = EXPECT_CHANNEL,
    expect_channel_id: str | None = EXPECT_CHANNEL_ID,
    category_id: str = DEFAULT_CATEGORY_ID,
    state_file: Path = DEFAULT_STATE_PATH,
    token_file: Path = DEFAULT_TOKEN_PATH,
    videos_root: Path | None = None,
    now: datetime | None = None,
    youtube=None,
) -> dict[str, Any]:
    """Preflight and (optionally) schedule one ClipNova ``Video_N`` folder.

    Mirrors the Sideplot safety contract (dry run by default, one active
    upload per IST day, fail-closed uncertain state, no blind retry) but uses
    the ClipNova token, state file and strict channel guard. In dry-run mode
    no network or token access occurs.
    """
    now = now or datetime.now(timezone.utc)
    folder = _resolve_folder(folder_arg, videos_root)
    master = check_master_file(folder / "master.mp4")

    metadata_file = folder / "metadata.txt"
    if not metadata_file.is_file():
        raise ScheduleError(f"metadata.txt not found: {metadata_file}")
    try:
        raw_metadata = metadata_file.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ScheduleError(f"metadata.txt is not UTF-8: {metadata_file}") from exc

    fields = parse_metadata_txt(raw_metadata)
    snippet = validate_youtube_metadata(fields)
    master_sha256 = sha256_file(master)

    qa_lines = check_clipnova_qa(work_report, master_sha256)

    cover_path = folder / "cover.jpg"
    if cover and not cover_path.is_file():
        raise ScheduleError(f"--cover was requested but cover.jpg is missing: {cover_path}")

    state_file = Path(state_file)
    lock = _state_lock(state_file)
    try:
        lock.acquire(timeout=sideplot.STATE_LOCK_TIMEOUT_SECONDS)
    except Timeout as exc:
        raise ScheduleError(
            f"state is locked by another scheduling operation ({state_file}.lock); try again"
        ) from exc
    try:
        state = load_state(state_file)
        key = _record_key(folder)
        existing = state["videos"].get(key)

        if (
            publish_at is None
            and isinstance(existing, dict)
            and str(existing.get("status", "")).strip().lower() == "completed"
            and existing.get("master_sha256") == master_sha256
            and sideplot._record_ist_day(existing) is not None
        ):
            publish_at_rfc3339 = str(existing["publish_at"])
            auto_slot = False
            noop = dict(existing)
        elif publish_at is None:
            publish_at_dt = _choose_daily_publish_at(state, now)
            auto_slot = True
            publish_at_rfc3339 = format_publish_at(publish_at_dt)
            noop = _check_existing_record(existing, master_sha256, publish_at_rfc3339)
        else:
            if not str(publish_at).strip():
                raise ScheduleError(
                    "--publish-at is empty; omit it to claim the next free 18:30 IST slot"
                )
            publish_at_dt = parse_publish_at(str(publish_at), now=now)
            auto_slot = False
            publish_at_rfc3339 = format_publish_at(publish_at_dt)
            noop = _check_existing_record(existing, master_sha256, publish_at_rfc3339)
        if noop is not None:
            result = {
                "status": "already_completed",
                "folder": str(folder),
                "video_id": noop.get("video_id"),
                "publish_at": noop.get("publish_at"),
                "state_file": str(state_file),
            }
            print(
                f"Already scheduled/uploaded as video {noop.get('video_id')} "
                f"(publish_at={noop.get('publish_at')}); nothing to do."
            )
            return result

        if not auto_slot:
            try:
                _check_same_day_collision(state, key, publish_at_dt)
            except ScheduleError as exc:
                raise ScheduleError(str(exc).replace("Sideplot upload", "ClipNova upload")) from exc

        summary_lines = [
            f"folder:            {folder}",
            f"master:            {master} ({master.stat().st_size} bytes, sha256 {master_sha256[:12]}...)",
            f"title:             {snippet['title']}",
            f"description:       {len(snippet['description'])} chars (verbatim, rights disclosures preserved)",
            f"tags:              {len(snippet['tags'])} tag(s), {len(', '.join(snippet['tags']))} chars",
            f"publish at:        {publish_at_rfc3339} (UTC)",
            (
                "slot:              auto-selected (next free 18:30 IST day)"
                if auto_slot
                else "slot:              explicit --publish-at"
            ),
            "privacy:           private (auto-publishes at publishAt)",
            f"category:          {category_id}",
            "audience:          selfDeclaredMadeForKids=false",
            f"expected channel:  {expect_channel!r}"
            + (f" (id {expect_channel_id!r})" if expect_channel_id else ""),
            *qa_lines,
            f"state file:        {state_file}",
        ]

        if not execute:
            print("DRY RUN - nothing was uploaded or scheduled. Re-run with --execute to proceed.\n")
            for line in summary_lines:
                print(f"  {line}")
            print("\nWould verify the authorized ClipNova channel, upload privately with publishAt,")
            print("verify the response, and persist the video id to the ClipNova state file.")
            if cover:
                print("Would then attempt to set cover.jpg as the custom thumbnail (best effort).")
            return {
                "status": "dry_run",
                "folder": str(folder),
                "publish_at": publish_at_rfc3339,
                "auto_slot": auto_slot,
                "master_sha256": master_sha256,
                "state_file": str(state_file),
            }

        service = youtube if youtube is not None else build_youtube_service(Path(token_file))
        channel = verify_clipnova_channel(service, expect_channel, expect_channel_id)

        # Persist the uncertain marker BEFORE the upload call. If the process
        # dies mid-upload the next run fails closed instead of retrying.
        record = {
            "folder": str(folder),
            "folder_name": folder.name,
            "master_sha256": master_sha256,
            "publish_at": publish_at_rfc3339,
            "status": "upload_uncertain",
            "video_id": None,
            "requested_at": _utc_now_iso(),
            "channel": channel,
        }
        _append_event(record, "upload_started", publish_at=publish_at_rfc3339)
        state["videos"][key] = record
        _atomic_write_json(state_file, state)

        try:
            response = upload_private_with_publish_at(
                service,
                master,
                title=snippet["title"],
                description=snippet["description"],
                tags=snippet["tags"],
                publish_at_rfc3339=publish_at_rfc3339,
                category_id=category_id,
            )
            video_id = verify_insert_response(response, publish_at_rfc3339)
        except UploadUncertainError as exc:
            record = dict(state["videos"][key])
            record["status"] = "upload_uncertain"
            record["last_error"] = str(exc)
            _append_event(record, "upload_uncertain", error=str(exc))
            state["videos"][key] = record
            _atomic_write_json(state_file, state)
            raise
        except Exception as exc:
            message = str(exc)
            record = dict(state["videos"][key])
            record["status"] = "upload_uncertain"
            record["last_error"] = message[:500]
            _append_event(record, "upload_uncertain", error=message[:500])
            state["videos"][key] = record
            try:
                _atomic_write_json(state_file, state)
            except Exception:
                pass  # pre-call marker still fails closed
            raise UploadUncertainError(
                f"upload failed with an unknown outcome ({message}). The video may "
                "exist on the channel. Check YouTube Studio before doing anything "
                "else; do not retry. Once verified, re-run with --clear-uncertain."
            ) from exc

        record = dict(state["videos"][key])
        record.update(
            {
                "status": "completed",
                "video_id": video_id,
                "uploaded_at": _utc_now_iso(),
                "channel": channel,
            }
        )
        record.pop("last_error", None)
        _append_event(record, "upload_completed", video_id=video_id)

        thumbnail_result: dict[str, Any] | None = None
        if cover:
            thumbnail_result = set_cover_thumbnail(service, video_id, cover_path)
            record["thumbnail"] = thumbnail_result
            _append_event(record, "thumbnail_attempted", ok=thumbnail_result.get("ok"))

        state["videos"][key] = record
        try:
            _atomic_write_json(state_file, state)
        except Exception as exc:
            print(f"\nWARNING: could not persist the final state file: {exc}")
            print(f"VIDEO ID: {video_id}  (publish_at={publish_at_rfc3339})")
            print("Record this video id manually; the state file may claim the upload is uncertain.")
            raise UploadUncertainError(
                f"upload succeeded (video id {video_id}) but the state file could not "
                "be updated; record the id manually before any further action"
            ) from exc

        result = {
            "status": "scheduled",
            "folder": str(folder),
            "video_id": video_id,
            "publish_at": publish_at_rfc3339,
            "auto_slot": auto_slot,
            "channel": channel,
            "thumbnail": thumbnail_result,
            "state_file": str(state_file),
        }
        for line in summary_lines:
            print(f"  {line}")
        print(f"\nDone. Video {video_id} uploaded as private; publishes at {publish_at_rfc3339}.")
        print(f"ClipNova channel verified: {channel['title']} ({channel['id']}).")
        if thumbnail_result is not None:
            if thumbnail_result.get("ok"):
                print("Custom thumbnail set from cover.jpg.")
            else:
                print(f"Custom thumbnail NOT set: {thumbnail_result.get('error')}")
        print(f"State persisted to {state_file}.")
        return result
    finally:
        lock.release()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="clipnova_youtube_schedule",
        description=(
            "Schedule one already-rendered ClipNova Video_N folder to the ClipNova "
            "channel as a private upload with publishAt. Without --execute this is "
            "a dry run (local checks only, no network). Uses a dedicated token, "
            "state file, client JSON and channel guard."
        ),
    )
    parser.add_argument("folder", nargs="?", help="Video_N folder path, or a bare Video_N name with --videos-root")
    parser.add_argument("--publish-at", help="optional RFC 3339 / ISO 8601 timestamp with explicit offset; omit to claim the next free 18:30 IST day")
    parser.add_argument("--work-report", type=Path, help="optional ClipNova QA report JSON; when given it must show a passed QA gate (and a matching master_sha256 if present)")
    parser.add_argument("--execute", action="store_true", help="actually upload; without this flag the tool only performs local checks")
    parser.add_argument("--cover", action="store_true", help="after upload, best-effort set cover.jpg as the custom thumbnail (needs a verified channel)")
    parser.add_argument("--expect-channel", default=EXPECT_CHANNEL, help="expected ClipNova channel title (exact, case-insensitive); default: Clip Nova")
    parser.add_argument("--expect-channel-id", default=EXPECT_CHANNEL_ID, help="expected channel id (exact); default is the authorized Clip Nova channel")
    parser.add_argument("--category-id", default=DEFAULT_CATEGORY_ID, help="YouTube category id; default: 24 (Entertainment)")
    parser.add_argument("--state-file", type=Path, default=DEFAULT_STATE_PATH, help="durable state file; default: ~/.clipnova_youtube_schedule_state.json")
    parser.add_argument("--token-file", type=Path, default=DEFAULT_TOKEN_PATH, help="schedule token file; default: ~/.clipnova_youtube_schedule_token.json")
    parser.add_argument("--client-secret", type=Path, default=DEFAULT_CLIENT_SECRET, help="OAuth client JSON path for ClipNova (used by --auth); never read/copied by this tool")
    parser.add_argument("--videos-root", type=Path, default=None, help="root used to resolve a bare Video_N folder name (or CLIPNOVA_VIDEOS_DIR); default: ClipNova final videos dir")
    parser.add_argument("--auth", action="store_true", help="one-time OAuth flow with --client-secret: create the dedicated ClipNova token, then exit")
    parser.add_argument("--clear-uncertain", action="store_true", help="after manual verification of an uncertain upload, mark the record abandoned so scheduling can proceed; deletes nothing")
    args = parser.parse_args(argv)

    try:
        if args.auth:
            authorize(Path(args.token_file), client_secret=Path(args.client_secret))
            return 0

        if not args.folder:
            parser.error("folder is required unless --auth is used")

        videos_root = Path(args.videos_root) if args.videos_root else _default_videos_root()
        folder = _resolve_folder(args.folder, videos_root)

        if args.clear_uncertain:
            clear_uncertain(Path(args.state_file), folder)
            return 0

        schedule_video(
            args.folder,
            args.publish_at,
            args.work_report,
            execute=args.execute,
            cover=args.cover,
            expect_channel=args.expect_channel,
            expect_channel_id=args.expect_channel_id,
            category_id=args.category_id,
            state_file=Path(args.state_file),
            token_file=Path(args.token_file),
            videos_root=videos_root,
        )
        return 0
    except UploadUncertainError as exc:
        print(f"\nUPLOAD OUTCOME UNKNOWN - manual recovery required.\n{exc}", file=sys.stderr)
        print("ClipNova state was left fail-closed; do NOT retry the upload.", file=sys.stderr)
        return 2
    except ScheduleError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted. If the upload was in flight, the state file fails closed; check YouTube Studio.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
