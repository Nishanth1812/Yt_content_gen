"""Schedule one already-rendered Sideplot ``Video_N`` folder to YouTube.

This tool is deliberately conservative. It schedules a finished Sideplot master
(``master.mp4`` + the YouTube fields of ``metadata.txt``) on the official
Sideplot Brand channel as a **private** upload with ``status.publishAt`` set,
which is the only way to schedule a publish through the Data API v3.

Safety contract:

* **Local preflight only unless ``--execute`` is passed.** Without it, the tool
  runs every local check (files, metadata constraints, time parsing, QA
  evidence, existing state) and prints what it would do. No network, no token,
  no upload happens. Execution is an explicit opt-in.
* **QA evidence is mandatory.** ``--work-report`` must point at the caller's
  work report JSON (e.g. the run's ``build_report.json`` or ``qa_report.json``)
  and must show a passed QA gate. A missing report, a failed QA status, or any
  recorded QA error aborts before anything else happens.
* **Rights disclosures are preserved verbatim.** The description is copied
  byte-for-byte from ``metadata.txt`` into ``snippet.description``. It is never
  truncated, re-worded or re-published without its fiction/rights credits. If
  it violates YouTube's length limit the tool fails instead of cutting the
  disclosure off the end.
* **The channel is verified before upload.** The authorized token must belong
  to the official Sideplot Brand channel (exact, case-insensitive title match,
  or an exact id when ``--expect-channel-id`` is given). Anything else aborts.
* **The token is separate.** ``~/.sideplot_youtube_schedule_token.json`` with
  only ``youtube.upload`` + ``youtube.readonly`` scopes. It is never printed,
  never shared with the analytics token, and never logged.
* **One video per IST calendar day.** ``--publish-at`` is optional. When it is
  omitted the tool picks the next free 18:30 +05:30 slot: today's slot if it is
  still in the future and unclaimed, otherwise the first unused IST day after
  the latest active state record. An explicit ``--publish-at`` is refused when
  any *other* active record already occupies that IST date. Abandoned records
  never reserve a day. Slot choice happens under the same state lock as the
  idempotency check, so two concurrent runs cannot claim the same day.
* **Durable, atomic, locked local state.** ``~/.sideplot_youtube_schedule_state.json``
  records the outcome of every attempt, written atomically under a file lock.
  Before any upload the tool persists an ``upload_uncertain`` marker; if the
  process dies before the outcome is known, the next run **fails closed** and
  requires manual recovery (check YouTube Studio, then ``--clear-uncertain``).
  There is no blind retry and no duplicate upload, ever.
* **Upload response is verified and the video id is persisted.** After
  ``videos.insert`` returns, the response is checked for the expected id,
  privacy (``private``) and the requested ``publishAt``. Anything unexpected
  means the video may exist anyway, so the run fails closed for manual
  recovery instead of retrying.
* **Cover thumbnail is optional.** ``--cover`` attempts ``thumbnails.set`` with
  ``cover.jpg`` after a verified upload. Custom thumbnails require a
  phone-verified channel; a failure is recorded and reported, never fatal, and
  never triggers a re-upload.

State statuses per video folder:

* ``upload_uncertain`` – the upload may or may not have happened. Blocks all
  further scheduling for that folder until an operator verifies and clears it.
* ``completed``        – upload verified, video id persisted. Re-running with
  the same ``--publish-at`` and the same master file is a no-op.
* ``abandoned``        – operator cleared an uncertain state after manual
  verification. Scheduling may proceed.

Usage::

    # Dry run: local checks only, prints what would happen. Nothing is uploaded.
    # --publish-at may be omitted: the tool then claims the next free 18:30 IST slot.
    python src/backend/sideplot_youtube_schedule.py "C:/Yt_Videos/Sideplot/Video_19" \\
        --work-report "path/to/build_report.json"

    # One-time authorization for the schedule token (scopes: upload + readonly):
    python src/backend/sideplot_youtube_schedule.py --auth

    # Actually schedule on an explicit 18:30 +05:30 slot (private, auto-publishes):
    python src/backend/sideplot_youtube_schedule.py Video_19 --videos-root "C:/Yt_Videos/Sideplot" \\
        --publish-at 2026-11-21T18:30:00+05:30 --work-report build_report.json --execute

    # After an uncertain upload has been verified/recovered manually:
    python src/backend/sideplot_youtube_schedule.py Video_19 --videos-root ... --clear-uncertain
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

from filelock import FileLock, Timeout

__all__ = [
    "DEFAULT_CATEGORY_ID",
    "DEFAULT_STATE_PATH",
    "DEFAULT_TOKEN_PATH",
    "SCOPES",
    "ScheduleError",
    "UploadUncertainError",
    "authorize",
    "build_youtube_service",
    "check_qa_evidence",
    "clear_uncertain",
    "main",
    "parse_metadata_txt",
    "parse_publish_at",
    "schedule_video",
    "verify_brand_channel",
    "verify_insert_response",
    "verify_reviewed_master",
]

#: Minimal scopes: upload the video and read back channels/videos for
#: verification. Nothing else.
SCOPES = (
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
)

DEFAULT_TOKEN_PATH = Path.home() / ".sideplot_youtube_schedule_token.json"
DEFAULT_STATE_PATH = Path.home() / ".sideplot_youtube_schedule_state.json"
# One shared SQLite store for every lane (YT_PUBLISH_DB overrides). The old
# ~/.publish_queue.sqlite3 and the JSON state files are imported once, read-only.
from backend.publish_state import (  # noqa: E402
    active_job_for_sha,
    default_publish_db,
    migrate_legacy_state,
    occupied_ist_days,
)

DEFAULT_QUEUE_PATH = default_publish_db()
STATE_VERSION = 1
STATE_LOCK_TIMEOUT_SECONDS = 10

#: YouTube category for Sideplot uploads (24 = Entertainment).
DEFAULT_CATEGORY_ID = "24"

TITLE_MAX_LENGTH = 100
DESCRIPTION_MAX_LENGTH = 5000
TAGS_TOTAL_MAX_LENGTH = 500
VIDEO_MAX_BYTES = 256 * 1024**3  # YouTube's hard per-video limit is 256 GB.
PUBLISH_AT_SKEW_TOLERANCE_SECONDS = 1.0

_UNCERTAIN_STATUSES = frozenset({"upload_uncertain", "upload_started"})

#: Sideplot's publishing clock. IST is a fixed UTC+05:30 offset, so no tzdata
#: dependency is needed. The scheduled daily slot is 18:30 IST (= 13:00Z).
IST = timezone(timedelta(hours=5, minutes=30))
DAILY_PUBLISH_HOUR = 18
DAILY_PUBLISH_MINUTE = 30


class ScheduleError(Exception):
    """Preflight or validation failure; nothing was uploaded."""


class UploadUncertainError(Exception):
    """The upload may have happened; its outcome is unknown.

    Fail closed: never retry automatically, never duplicate. An operator must
    check YouTube Studio and then use ``--clear-uncertain`` once verified.
    """


# ---------------------------------------------------------------------------
# metadata.txt parsing
# ---------------------------------------------------------------------------

_UNDERLINE_RE = re.compile(r"^=+\s*$")

# Normalised (lower-cased, single-spaced) header -> (platform_switch, field).
# A platform switch selects the default context for the bare field keys that
# follow it. Recognising a fixed set of headers keeps stray all-caps lines
# inside descriptions (e.g. "VISUAL SOURCES AND RIGHTS") from being mistaken
# for section boundaries.
_KNOWN_HEADERS: dict[str, tuple[str | None, str | None]] = {
    "youtube shorts": ("youtube", None),
    "youtube title": ("youtube", "title"),
    "youtube description": ("youtube", "description"),
    "youtube tags": ("youtube", "tags"),
    "instagram reels": ("instagram", None),
    "instagram caption": ("instagram", "caption"),
    "instagram hashtags": ("instagram", "hashtags"),
    "instagram alt text": ("instagram", "alt_text"),
    "title": (None, "title"),
    "description": (None, "description"),
    "tags": (None, "tags"),
    "caption": (None, "caption"),
    "hashtags": (None, "hashtags"),
    "alt text": (None, "alt_text"),
}


def _normalise_header(line: str) -> str:
    return re.sub(r"\s+", " ", line.strip().lower())


def parse_metadata_txt(text: str) -> dict[str, str]:
    """Parse an upload folder's ``metadata.txt`` into raw section bodies.

    Returns a mapping with the keys ``title``, ``description`` and ``tags``
    (the YouTube fields), or raises ``ScheduleError`` listing exactly what is
    missing. Only YouTube fields are extracted; the Instagram sections are
    parsed to delimit the YouTube ones but their content is not returned.

    The parser tolerates the two layouts seen in the wild:

    * ``YOUTUBE SHORTS`` / ``INSTAGRAM REELS`` blocks with bare ``TITLE``,
      ``DESCRIPTION``, ``TAGS`` keys (with optional ``====`` underline rows), and
    * ``YOUTUBE TITLE`` / ``YOUTUBE DESCRIPTION`` / ``YOUTUBE TAGS`` flat keys.
    """
    if not isinstance(text, str) or not text.strip():
        raise ScheduleError("metadata.txt is empty or unreadable")

    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    sections: dict[tuple[str, str], list[str]] = {}
    context = "youtube"  # files always open with the YouTube block
    current: tuple[str, str] | None = None

    def flush(target: tuple[str, str] | None, body: list[str]) -> None:
        if target is not None:
            sections.setdefault(target, []).extend(body)

    body: list[str] = []
    for raw in lines:
        line = raw.rstrip()
        if _UNDERLINE_RE.match(line):
            continue
        header = _KNOWN_HEADERS.get(_normalise_header(line))
        if header is not None:
            flush(current, body)
            body = []
            platform, field = header
            if platform is not None:
                context = platform
            current = (context, field) if field else None
            continue
        if current is not None:
            body.append(line)
    flush(current, body)

    def field(name: str) -> str:
        return "\n".join(sections.get(("youtube", name), [])).strip()

    missing = [name for name in ("title", "description") if not field(name)]
    if missing:
        raise ScheduleError(
            "metadata.txt is missing the YouTube "
            + " and ".join(missing)
            + " section(s); expected 'YOUTUBE SHORTS' with TITLE/DESCRIPTION/TAGS "
            "or 'YOUTUBE TITLE'/'YOUTUBE DESCRIPTION'/'YOUTUBE TAGS'"
        )
    return {"title": field("title"), "description": field("description"), "tags": field("tags")}


def parse_tags(raw: str) -> list[str]:
    """Split a TAGS block into a de-duplicated tag list (order preserved)."""
    if not raw:
        return []
    seen: set[str] = set()
    tags: list[str] = []
    for chunk in re.split(r"[,\n]", raw):
        tag = chunk.strip()
        if not tag:
            continue
        key = tag.casefold()
        if key in seen:
            continue
        seen.add(key)
        tags.append(tag)
    return tags


def validate_youtube_metadata(fields: Mapping[str, str]) -> dict[str, Any]:
    """Validate the YouTube snippet against YouTube's hard constraints.

    Raises ``ScheduleError`` with every violation found. The description is
    returned unchanged; rights disclosures are never truncated to fit.
    """
    problems: list[str] = []
    title = fields["title"].strip()
    description = fields["description"].strip()
    if not title:
        problems.append("YouTube title is empty")
    elif len(title) > TITLE_MAX_LENGTH:
        problems.append(
            f"YouTube title is {len(title)} characters; the limit is {TITLE_MAX_LENGTH}"
        )
    if not description:
        problems.append("YouTube description is empty")
    elif len(description) > DESCRIPTION_MAX_LENGTH:
        problems.append(
            f"YouTube description is {len(description)} characters; the limit is "
            f"{DESCRIPTION_MAX_LENGTH}. The description is preserved verbatim (rights "
            "disclosures must not be cut) - trim it in metadata.txt instead"
        )
    tags = parse_tags(fields.get("tags", ""))
    tags_total = len(", ".join(tags))
    if tags_total > TAGS_TOTAL_MAX_LENGTH:
        problems.append(
            f"YouTube tags total {tags_total} characters; the limit is "
            f"{TAGS_TOTAL_MAX_LENGTH} (', '-joined). Trim tags in metadata.txt"
        )
    if problems:
        raise ScheduleError("metadata constraints violated: " + "; ".join(problems))
    return {"title": title, "description": description, "tags": tags}


# ---------------------------------------------------------------------------
# time parsing
# ---------------------------------------------------------------------------

def _parse_aware_datetime(value: str, *, what: str) -> datetime:
    """Parse an aware ISO 8601 / RFC 3339 timestamp; no recency constraint."""
    text = (value or "").strip()
    if not text:
        raise ScheduleError(f"{what} is empty")
    candidate = text[:-1] + "+00:00" if text.upper().endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise ScheduleError(f"{what} {value!r} is not a valid ISO 8601 / RFC 3339 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ScheduleError(f"{what} {value!r} has no timezone offset")
    return parsed.astimezone(timezone.utc)


def parse_publish_at(value: str, *, now: datetime | None = None) -> datetime:
    """Parse ``--publish-at`` into an aware UTC datetime, in the future.

    Requires an explicit UTC offset (``Z`` accepted). Naive datetimes and past
    timestamps are rejected.
    """
    try:
        parsed = _parse_aware_datetime(value, what="--publish-at")
    except ScheduleError as exc:
        raise ScheduleError(
            f"{exc} (example: 2026-11-21T18:30:00+05:30)"
        ) from exc
    reference = now.astimezone(timezone.utc) if now is not None else datetime.now(timezone.utc)
    if parsed <= reference:
        raise ScheduleError(
            f"--publish-at {value!r} is not in the future (reference time "
            f"{reference.isoformat(timespec='seconds')})"
        )
    return parsed


def format_publish_at(moment: datetime) -> str:
    """RFC 3339 UTC representation accepted by the YouTube Data API."""
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# one slot per IST day
# ---------------------------------------------------------------------------

def _ist_day(moment: datetime) -> date:
    """The IST calendar date an instant falls on."""
    return moment.astimezone(IST).date()


def _daily_slot(day: date) -> datetime:
    """18:30 IST on ``day``, as an aware UTC datetime."""
    return datetime(
        day.year, day.month, day.day, DAILY_PUBLISH_HOUR, DAILY_PUBLISH_MINUTE, tzinfo=IST
    ).astimezone(timezone.utc)


def _is_active_record(record: Any) -> bool:
    """Completed or uncertain records reserve an IST day; abandoned ones do not."""
    if not isinstance(record, Mapping):
        return False
    status = str(record.get("status", "")).strip().lower()
    return status == "completed" or status in _UNCERTAIN_STATUSES


def _record_ist_day(record: Mapping[str, Any]) -> date | None:
    """IST calendar date of a state record's publish_at, or None if unusable."""
    raw = record.get("publish_at")
    if not raw:
        return None
    try:
        return _ist_day(_parse_aware_datetime(str(raw), what="state publish_at"))
    except ScheduleError:
        return None


def _active_ist_days(
    state: Mapping[str, Any], *, exclude_key: str | None = None
) -> set[date]:
    videos = state.get("videos", {})
    days: set[date] = set()
    for key, record in videos.items():
        if key == exclude_key:
            continue
        if _is_active_record(record):
            day = _record_ist_day(record)
            if day is None:
                raise ScheduleError(
                    "an active schedule record has no valid publish_at; inspect and recover "
                    "the local schedule state before scheduling another video"
                )
            days.add(day)
    return days


def _choose_daily_publish_at(state: Mapping[str, Any], now: datetime, extra_days: set[date] | None = None) -> datetime:
    """Pick the next free 18:30 IST slot.

    Today's slot wins when it is still in the future and no active record owns
    that IST date. Otherwise start one day after the latest active record (or
    after today when there is none) and advance to the first unused day.
    """
    reference = now.astimezone(timezone.utc)
    today = _ist_day(reference)
    used = _active_ist_days(state) | set(extra_days or ())

    todays_slot = _daily_slot(today)
    if todays_slot > reference and today not in used:
        return todays_slot

    day = max(used | {today}) + timedelta(days=1)
    while day in used:
        day += timedelta(days=1)
    return _daily_slot(day)


def _check_same_day_collision(
    state: Mapping[str, Any], folder_key: str, publish_at_dt: datetime,
    extra_days: set[date] | None = None,
) -> None:
    """Refuse an explicit slot that another active record already occupies.

    The folder's own record is deliberately skipped: ``_check_existing_record``
    owns that decision (exact same-folder/same-file/same-time is a no-op, and a
    changed master or time is already refused there).
    """
    day = _ist_day(publish_at_dt)
    if day in _active_ist_days(state, exclude_key=folder_key) | set(extra_days or ()):
        raise ScheduleError(
            f"another active Sideplot upload already occupies {day.isoformat()} IST. "
            "Pick a different --publish-at date, or omit it to claim the next free "
            "18:30 IST slot. Abandoned records do not reserve a day."
        )


# ---------------------------------------------------------------------------
# QA evidence
# ---------------------------------------------------------------------------

_PASS_STATUS = "PASS"
_REVIEW_READY = "READY_FOR_REVIEW"


def check_qa_evidence(report: Any) -> list[str]:
    """Validate a caller-provided work report shows a passed QA gate.

    Returns the human-readable evidence lines on success; raises
    ``ScheduleError`` otherwise. Accepts the shapes this project writes:

    * ``build_report.json`` (``status: READY_FOR_REVIEW``, ``qa: "passed"``),
    * ``qa_report.json`` (``status: READY_FOR_REVIEW``, ``summary.status:
      "PASS"``, ``errors: []``), and
    * minimal reports with ``passed: true``.
    """
    if not isinstance(report, Mapping):
        raise ScheduleError("work report must be a JSON object")

    problems: list[str] = []

    status = report.get("status")
    if status is not None and str(status).strip().upper() != _REVIEW_READY:
        problems.append(f"work report status is {status!r}, expected READY_FOR_REVIEW")

    for key in ("errors", "qa_errors"):
        errors = report.get(key)
        if errors:
            problems.append(f"work report records {key}: {errors}")

    if report.get("failed_stage"):
        problems.append(f"work report records failed_stage: {report['failed_stage']!r}")

    def _status_of(node: Any) -> str | None:
        if isinstance(node, Mapping):
            value = node.get("status")
            return str(value).strip().upper() if value is not None else None
        return None

    summary_status = _status_of(report.get("summary"))
    qa_node = report.get("qa")
    qa_status = _status_of(qa_node)
    passed_flag = report.get("passed")

    if summary_status is not None and summary_status != _PASS_STATUS:
        problems.append(f"work report summary.status is {summary_status!r}, expected PASS")
    if qa_status is not None and qa_status != _PASS_STATUS:
        problems.append(f"work report qa.status is {qa_status!r}, expected PASS")
    if passed_flag is not None and passed_flag is not True:
        problems.append(f"work report 'passed' is {passed_flag!r}, expected true")

    positive_signals = []
    if passed_flag is True:
        positive_signals.append("passed=true")
    if isinstance(qa_node, str) and qa_node.strip().lower() == "passed":
        positive_signals.append("qa='passed'")
    if qa_status == _PASS_STATUS:
        positive_signals.append("qa.status=PASS")
    if summary_status == _PASS_STATUS:
        positive_signals.append("summary.status=PASS")

    if problems:
        raise ScheduleError("QA gate not passed: " + "; ".join(problems))
    if not positive_signals:
        raise ScheduleError(
            "work report has no positive QA evidence (looked for passed=true, "
            "qa='passed', qa.status=PASS or summary.status=PASS); refusing to schedule"
        )
    return [f"QA evidence OK ({', '.join(positive_signals)})"]


def load_work_report(path: Path) -> Mapping[str, Any]:
    path = Path(path)
    if not path.is_file():
        raise ScheduleError(f"work report not found: {path}")
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ScheduleError(f"work report is not valid JSON: {path} ({exc})") from exc
    if not isinstance(report, Mapping):
        raise ScheduleError(f"work report must be a JSON object: {path}")
    return report


# ---------------------------------------------------------------------------
# master file + hashing
# ---------------------------------------------------------------------------

def check_master_file(path: Path) -> Path:
    path = Path(path)
    if not path.is_file():
        raise ScheduleError(f"master.mp4 not found: {path}")
    if path.suffix.lower() != ".mp4":
        raise ScheduleError(f"master must be an .mp4 file: {path}")
    size = path.stat().st_size
    if size <= 0:
        raise ScheduleError(f"master.mp4 is empty: {path}")
    if size > VIDEO_MAX_BYTES:
        raise ScheduleError(f"master.mp4 is {size} bytes; YouTube's per-video limit is 256 GB")
    return path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_reviewed_master(master: Path, report_path: Path, waived_gates: frozenset[str] = frozenset()) -> list[str]:
    """Bind upload approval to the reviewed media and the full production QA.

    ``waived_gates`` is an explicit operator waiver: only the named failed gates
    are accepted. Returns the failed gate names that were waived (empty if none).
    """
    report_path = Path(report_path)
    reviewed_master = report_path.parent / "master.mp4"
    if not reviewed_master.is_file() or sha256_file(reviewed_master) != sha256_file(master):
        raise ScheduleError("work report does not match the upload master")
    qa_path = report_path.parent / "qa_report.json"
    qa = load_work_report(qa_path)
    check_qa_evidence(qa)
    if qa.get("master_sha256") != sha256_file(master):
        raise ScheduleError("QA report does not match the upload master")
    production = qa.get("production_qa")
    if not isinstance(production, Mapping):
        raise ScheduleError("production QA did not pass; refusing to schedule")
    failures = [str(f.get("name")) for f in production.get("failures") or [] if isinstance(f, Mapping)]
    if production.get("passed") is True and not failures:
        return []
    unwaived = sorted(set(failures) - set(waived_gates))
    if not failures or unwaived:
        raise ScheduleError(
            "production QA did not pass; refusing to schedule"
            + (f" (failed gates not waived: {', '.join(unwaived)})" if unwaived else "")
        )
    return sorted(failures)


# ---------------------------------------------------------------------------
# durable, locked, atomic state
# ---------------------------------------------------------------------------

def _default_state() -> dict[str, Any]:
    return {"version": STATE_VERSION, "videos": {}}


def load_state(path: Path) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        return _default_state()
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ScheduleError(
            f"state file {path} is not valid JSON; refusing to overwrite it. "
            "Manual recovery required."
        ) from exc
    if not isinstance(state, Mapping) or not isinstance(state.get("videos"), Mapping):
        raise ScheduleError(
            f"state file {path} has an unexpected structure; refusing to overwrite "
            "it. Manual recovery required."
        )
    state = dict(state)
    state["version"] = STATE_VERSION
    return state


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _record_key(folder: Path) -> str:
    return str(Path(folder).resolve())


def _state_lock(state_file: Path) -> FileLock:
    lock_path = Path(str(state_file) + ".lock")
    return FileLock(str(lock_path), timeout=STATE_LOCK_TIMEOUT_SECONDS)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _append_event(record: dict[str, Any], event: str, **details: Any) -> None:
    events = record.setdefault("events", [])
    entry = {"at": _utc_now_iso(), "event": event}
    entry.update({key: value for key, value in details.items() if value not in (None, "")})
    events.append(entry)


def _check_existing_record(
    record: Mapping[str, Any] | None, master_sha256: str, publish_at_rfc3339: str
) -> dict[str, Any] | None:
    """Apply the idempotency rules to an existing state record.

    Returns a completed record to no-op on, or ``None`` to proceed. Raises
    ``ScheduleError`` when the folder must not be re-scheduled.
    """
    if record is None:
        return None
    status = str(record.get("status", "")).strip().lower()
    if status in _UNCERTAIN_STATUSES:
        raise ScheduleError(
            "the previous run for this folder ended with an upload of unknown outcome "
            f"(status={status!r}, video_id={record.get('video_id')!r}, state file "
            "kept untouched). Do NOT retry: the upload may already exist on the "
            "channel. Check YouTube Studio, upload/verify manually if needed, then "
            "re-run with --clear-uncertain once you know the outcome."
        )
    if status == "completed":
        same_master = record.get("master_sha256") == master_sha256
        same_time = record.get("publish_at") == publish_at_rfc3339
        if same_master and same_time:
            return dict(record)
        raise ScheduleError(
            "this folder is already published/scheduled as video "
            f"{record.get('video_id')!r} (publish_at={record.get('publish_at')!r}). "
            "Refusing to upload a duplicate. Change the schedule in YouTube "
            "Studio, or re-render into a new Video_N folder."
        )
    if status == "abandoned":
        return None
    raise ScheduleError(
        f"state file holds an unrecognised status {status!r} for this folder; "
        "manual recovery required"
    )


def clear_uncertain(state_file: Path, folder: Path) -> bool:
    """Mark an operator-verified uncertain record as abandoned.

    Never deletes data. Returns True when a record was cleared, False when
    there was nothing uncertain to clear.
    """
    lock = _state_lock(state_file)
    try:
        lock.acquire(timeout=STATE_LOCK_TIMEOUT_SECONDS)
    except Timeout as exc:
        raise ScheduleError(f"state is locked by another operation ({exc}); try again") from exc
    try:
        state = load_state(state_file)
        key = _record_key(folder)
        record = state["videos"].get(key)
        if not isinstance(record, Mapping):
            print(f"No state record for {folder}; nothing to clear.")
            return False
        status = str(record.get("status", "")).strip().lower()
        if status not in _UNCERTAIN_STATUSES:
            print(f"State for {folder} is {status!r} (not uncertain); nothing to clear.")
            return False
        record = dict(record)
        record["status"] = "abandoned"
        record["cleared_at"] = _utc_now_iso()
        _append_event(record, "cleared_uncertain", previous_status=status)
        state["videos"][key] = record
        _atomic_write_json(state_file, state)
        print(
            f"Marked the uncertain record for {folder} as 'abandoned'. "
            "Scheduling may proceed; nothing was uploaded or deleted."
        )
        return True
    finally:
        lock.release()


# ---------------------------------------------------------------------------
# YouTube service
# ---------------------------------------------------------------------------

def _write_credentials_file(token_file: Path, creds) -> None:
    """Serialize and persist schedule credentials atomically.

    ``Credentials.to_json_file`` was removed from google-auth; ``to_json()`` is
    the supported serializer. The JSON string is written into a same-directory
    ``mkstemp`` file, flushed/fsynced, then promoted with ``os.replace`` so a
    concurrent reader sees either the whole old token or the whole new one,
    never a partially written one. Token contents are never printed or logged.

    Privacy / ACL limitation (Windows): ``os.replace`` creates a *new* file that
    inherits the containing directory's ACL; a custom DACL on a previous token
    is not carried over. Windows ``chmod`` cannot set a DACL (it only toggles
    the read-only attribute), so it is deliberately not used on Windows. Token
    privacy there relies on the containing directory being private to the user
    (the defaults, ``~``, are). On POSIX, ``chmod 0o600`` is applied on a
    best-effort basis. Copying a Windows DACL would need pywin32/Win32 security
    APIs, which are not an installed dependency; we do not invent a fragile
    ctypes/subprocess re-implementation that could fail open or leak the token.
    """
    token_file = Path(token_file)
    payload = creds.to_json()
    token_file.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(token_file.parent), prefix=token_file.name + ".", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if os.name != "nt":
            try:
                os.chmod(tmp_name, 0o600)
            except OSError:
                pass  # best-effort; POSIX mode bits unavailable on some filesystems
        os.replace(tmp_name, token_file)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def build_youtube_service(token_file: Path):
    """Build an authorized YouTube service from the schedule token.

    Never prints token contents. Refreshes (and re-persists) an expired token
    when a refresh token is available; otherwise fails with instructions.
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
            f"schedule token not found: {token_file}. Create it once with: "
            "python src/backend/sideplot_youtube_schedule.py --auth"
        )
    try:
        creds = Credentials.from_authorized_user_file(str(token_file), list(SCOPES))
    except Exception as exc:
        raise ScheduleError(f"schedule token at {token_file} could not be loaded") from exc

    if creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except Exception as exc:
            raise ScheduleError(
                f"schedule token at {token_file} is expired and could not be refreshed; "
                "re-authorize with: python src/backend/sideplot_youtube_schedule.py --auth"
            ) from exc
        try:
            _write_credentials_file(token_file, creds)
        except (OSError, ValueError, TypeError):
            # Non-fatal: the in-memory token is valid for this run. A later run
            # will simply refresh again if the refreshed token was not saved.
            pass

    if not creds.valid:
        raise ScheduleError(
            f"schedule token at {token_file} is not valid; "
            "re-authorize with: python src/backend/sideplot_youtube_schedule.py --auth"
        )
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def authorize(token_file: Path) -> None:
    """One-time OAuth flow that writes the schedule token (--auth)."""
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as exc:
        raise ScheduleError(
            "google-auth-oauthlib is not installed; install the project requirements first"
        ) from exc

    secrets = Path(__file__).resolve().parent / "client_secrets.json"
    if not secrets.is_file():
        raise ScheduleError(
            f"client_secrets.json not found at {secrets}; download the OAuth client "
            "secret (Desktop app) from Google Cloud Console first"
        )
    try:
        flow = InstalledAppFlow.from_client_secrets_file(str(secrets), list(SCOPES))
        creds = flow.run_local_server(
            port=8080,
            authorization_prompt_message="Please authorize the Sideplot scheduler: {url}",
            success_message="Schedule token saved. You can close this window.",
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
            f"could not write the schedule token to {token_file} ({exc}); "
            "check the path/permissions, then re-run --auth"
        ) from exc
    except (ValueError, TypeError) as exc:
        raise ScheduleError(
            "the authorized credentials could not be serialized "
            f"({type(exc).__name__}); no token was written, re-run --auth"
        ) from exc
    print(f"Schedule token saved to {token_file} (scopes: youtube.upload, youtube.readonly).")


def verify_brand_channel(youtube, expect_name: str = "Sideplot", expect_id: str | None = None) -> dict[str, str]:
    """Verify the authorized token belongs to the official Sideplot Brand channel."""
    try:
        response = youtube.channels().list(part="snippet", mine=True).execute()
    except Exception as exc:
        raise ScheduleError(f"could not verify the authorized channel: {exc}") from exc
    items = list(response.get("items") or []) if isinstance(response, Mapping) else []
    if not items:
        raise ScheduleError(
            "the authorized token sees no YouTube channel; refusing to upload"
        )
    channel = items[0]
    channel_id = str(channel.get("id") or "").strip()
    title = str((channel.get("snippet") or {}).get("title") or "").strip()
    if expect_id:
        if channel_id != expect_id:
            raise ScheduleError(
                f"authorized channel id {channel_id!r} != expected {expect_id!r}; "
                "refusing to upload to the wrong channel"
            )
    else:
        if not title or title.casefold() != expect_name.strip().casefold():
            raise ScheduleError(
                f"authorized channel {title!r} is not the official Sideplot Brand "
                f"channel (expected title {expect_name!r}); refusing to upload. "
                "Use --expect-channel/--expect-channel-id if the brand channel "
                "was renamed."
            )
    return {"id": channel_id, "title": title}


def verify_insert_response(response: Any, publish_at_rfc3339: str) -> str:
    """Verify the videos.insert response; return the video id.

    Raises ``UploadUncertainError`` when the response does not prove a clean
    private-scheduled upload: the video may exist, so no retry is allowed.
    """
    if not isinstance(response, Mapping):
        raise UploadUncertainError(
            "upload response was not a JSON object; the video may exist. "
            "Check YouTube Studio before doing anything else."
        )
    video_id = response.get("id")
    if not isinstance(video_id, str) or not video_id.strip():
        raise UploadUncertainError(
            "upload response carried no video id; the video may exist. "
            "Check YouTube Studio before doing anything else."
        )
    video_id = video_id.strip()
    status = response.get("status") if isinstance(response.get("status"), Mapping) else {}

    privacy = str(status.get("privacyStatus") or "").strip().lower()
    if privacy != "private":
        raise UploadUncertainError(
            f"upload returned privacyStatus={privacy!r}, expected 'private'. The video "
            "exists and may be public now. Check YouTube Studio immediately; do not retry."
        )

    reported_publish_at = status.get("publishAt")
    if reported_publish_at:
        try:
            expected = _parse_aware_datetime(publish_at_rfc3339, what="publishAt")
            actual = _parse_aware_datetime(str(reported_publish_at), what="response publishAt")
            skew = abs((actual - expected).total_seconds())
        except ScheduleError:
            skew = None
        if skew is None or skew != 0:
            raise UploadUncertainError(
                f"upload reports publishAt={reported_publish_at!r}, expected "
                f"{publish_at_rfc3339!r}; the video exists with a different schedule. "
                "Fix it in YouTube Studio; do not retry."
            )
    else:
        raise UploadUncertainError(
            "upload response omitted publishAt; check YouTube Studio before retrying."
        )
    return video_id


def upload_private_with_publish_at(
    youtube,
    video_path: Path,
    *,
    title: str,
    description: str,
    tags: list[str],
    publish_at_rfc3339: str,
    category_id: str,
) -> Mapping[str, Any]:
    from googleapiclient.http import MediaFileUpload

    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": list(tags),
            "categoryId": category_id,
            "defaultLanguage": "en",
        },
        "status": {
            "privacyStatus": "private",
            "publishAt": publish_at_rfc3339,
            "selfDeclaredMadeForKids": False,
        },
    }
    media = MediaFileUpload(
        str(video_path), chunksize=-1, resumable=True, mimetype="video/mp4"
    )
    request = youtube.videos().insert(
        part="snippet,status", body=body, media_body=media, notifySubscribers=True
    )
    response = None
    while response is None:
        _, response = request.next_chunk()
    return response


def set_cover_thumbnail(youtube, video_id: str, cover_path: Path) -> dict[str, Any]:
    """Best-effort custom thumbnail. Never raises; reports limitations."""
    try:
        from googleapiclient.http import MediaFileUpload

        media = MediaFileUpload(str(cover_path), mimetype="image/jpeg")
        youtube.thumbnails().set(videoId=video_id, media_body=media).execute()
        return {"attempted": True, "ok": True}
    except Exception as exc:
        message = re.sub(r"\s+", " ", str(exc))[:300]
        return {
            "attempted": True,
            "ok": False,
            "error": message,
            "note": (
                "custom thumbnails require a phone-verified channel; a failure here "
                "does not affect the scheduled upload and was not retried"
            ),
        }


# ---------------------------------------------------------------------------
# orchestration
# ---------------------------------------------------------------------------

def _resolve_folder(folder_arg: str, videos_root: Path | None) -> Path:
    candidate = Path(folder_arg)
    if candidate.is_dir():
        return candidate.resolve()
    name = folder_arg.strip()
    if re.fullmatch(r"[A-Za-z0-9_.-]+", name):
        root = Path(videos_root) if videos_root else _default_videos_root()
        resolved = root / name
        if resolved.is_dir():
            return resolved.resolve()
    raise ScheduleError(
        f"folder not found: {folder_arg!r}. Pass the Video_N path itself, or a bare "
        "Video_N name together with --videos-root."
    )


def _default_videos_root() -> Path:
    from core.config import PipelineConfig

    env = os.environ.get("SIDEPLOT_VIDEOS_DIR")
    if env:
        return Path(env).expanduser()
    return Path(PipelineConfig.sideplot_videos_dir)


def _schedule_video_with_queue(
    *, folder, master, master_sha256, cover_path, snippet, publish_at_dt,
    publish_at_rfc3339, work_report, queue_db, state_file, execute, cover,
    expect_channel, expect_channel_id, category_id, token_file, youtube, now,
    summary_lines,
) -> dict[str, Any]:
    """Run the reviewed Sideplot upload through the shared durable queue."""
    from backend.publish_queue import PublishJobSpec, PublishQueue, UploadState, approval_digest
    from pipeline.qa.gates import require_publishable

    run_dir = Path(work_report).parent
    report = require_publishable(run_dir)
    spec = PublishJobSpec(
        channel="Sideplot",
        # QA evidence names the work-dir master (verified byte-identical to the Video_N copy).
        video_path=run_dir / "master.mp4",
        video_sha256=master_sha256,
        title=snippet["title"],
        description=snippet["description"],
        tags=tuple(snippet["tags"]),
        publish_at_utc=publish_at_dt,
        approval_hash="",
    )
    spec = PublishJobSpec(
        spec.channel, spec.video_path, spec.video_sha256, spec.title,
        spec.description, spec.tags, spec.publish_at_utc,
        approval_digest(spec, report),
    )
    if not execute:
        print("DRY RUN - nothing was added to the publish queue or uploaded. Re-run with --execute to proceed.\n")
        for line in summary_lines:
            print(f"  {line}")
        return {
            "status": "dry_run", "folder": str(folder),
            "publish_at": publish_at_rfc3339, "master_sha256": master_sha256,
            "queue_db": str(queue_db),
        }

    # Construct the queue only for real runs: a dry run must not create the
    # SQLite file or take a write handle on the shared queue.
    queue = PublishQueue(queue_db)
    try:
        job_id = queue.enqueue(spec, run_dir)
    except Exception as exc:
        raise ScheduleError(f"shared publish queue rejected Sideplot master: {exc}") from exc
    job = queue.get(job_id)
    if job.state == UploadState.SCHEDULED:
        return {
            "status": "already_completed", "folder": str(folder),
            "job_id": job_id, "video_id": job.youtube_video_id,
            "publish_at": publish_at_rfc3339, "queue_db": str(queue_db),
        }
    if job.state == UploadState.UNCERTAIN:
        raise ScheduleError(
            f"Sideplot queue job {job_id} has an uncertain upload outcome; "
            "check YouTube Studio and reconcile it before retrying"
        )
    if job.state != UploadState.QUEUED:
        raise ScheduleError(f"Sideplot queue job {job_id} is {job.state.value}; refusing a second upload")

    service = youtube if youtube is not None else build_youtube_service(token_file)
    channel = verify_brand_channel(service, expect_channel, expect_channel_id)
    claim = queue.claim_next(now, "sideplot-youtube-schedule", channel="Sideplot")
    if claim is None:
        raise ScheduleError("shared publish queue is paused or has no claimable Sideplot job")
    if claim.job_id != job_id:
        queue.release_claim(claim.job_id, claim.claim_token)
        raise ScheduleError(
            f"another publish queue job ({claim.job_id}) is ahead of this Sideplot job; "
            "let the shared worker process the queue"
        )
    try:
        queue.mark_uploading(job_id, claim.claim_token)
    except Exception as exc:
        queue.release_claim(job_id, claim.claim_token)
        raise ScheduleError(f"Sideplot upload intent was not recorded: {exc}") from exc

    try:
        response = upload_private_with_publish_at(
            service, master, title=snippet["title"],
            description=snippet["description"], tags=snippet["tags"],
            publish_at_rfc3339=publish_at_rfc3339, category_id=category_id,
        )
        video_id = verify_insert_response(response, publish_at_rfc3339)
    except Exception as exc:
        try:
            queue.mark_uncertain(job_id, str(exc), claim.claim_token)
        except Exception:
            pass  # Persisted upload intent remains fail-closed if the process or DB failed.
        if isinstance(exc, UploadUncertainError):
            raise
        raise UploadUncertainError(
            f"Sideplot upload outcome is unknown ({exc}); inspect YouTube Studio before reconciliation"
        ) from exc

    # Persist the remote receipt before thumbnail work or other optional operations.
    queue.record_receipt(job_id, video_id, claim.claim_token)
    try:
        queue.mark_scheduled(job_id, video_id, "private", publish_at_dt, claim.claim_token)
    except Exception as exc:
        raise UploadUncertainError(
            f"video {video_id} exists, but queue verification failed; reconcile job {job_id}"
        ) from exc

    thumbnail_result = set_cover_thumbnail(service, video_id, cover_path) if cover else None
    record = {
        "folder": str(folder), "folder_name": folder.name,
        "master_sha256": master_sha256, "publish_at": publish_at_rfc3339,
        "status": "completed", "video_id": video_id,
        "job_id": job_id, "thumbnail": thumbnail_result,
        "channel": channel, "uploaded_at": _utc_now_iso(),
    }
    _append_event(record, "upload_completed", video_id=video_id)
    if thumbnail_result is not None:
        _append_event(record, "thumbnail_attempted", ok=thumbnail_result.get("ok"))
    try:
        state = load_state(state_file)
        state["videos"][_record_key(folder)] = record
        _atomic_write_json(state_file, state)
    except Exception as exc:
        # The SQLite queue already has the durable receipt and SCHEDULED state.
        print(f"WARNING: Sideplot queue has video {video_id}, but optional state mirror failed: {exc}")

    result = {
        "status": "scheduled", "folder": str(folder), "job_id": job_id,
        "video_id": video_id, "publish_at": publish_at_rfc3339,
        "channel": channel, "thumbnail": thumbnail_result,
        "queue_db": str(queue_db),
    }
    for line in summary_lines:
        print(f"  {line}")
    print(f"\nDone. Video {video_id} uploaded as private; publishes at {publish_at_rfc3339}.")
    if thumbnail_result is not None and not thumbnail_result.get("ok"):
        print(f"Custom thumbnail NOT set: {thumbnail_result.get('error')}")
    return result


def schedule_video(
    folder_arg: str,
    publish_at: str | None,
    work_report: Path,
    *,
    execute: bool = False,
    cover: bool = False,
    expect_channel: str = "Sideplot",
    expect_channel_id: str | None = None,
    category_id: str = DEFAULT_CATEGORY_ID,
    state_file: Path = DEFAULT_STATE_PATH,
    queue_db: Path | None = None,
    token_file: Path = DEFAULT_TOKEN_PATH,
    videos_root: Path | None = None,
    now: datetime | None = None,
    youtube=None,
    waived_gates: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Preflight and (optionally) schedule one Video_N folder.

    ``waived_gates`` names failed production-QA gates the operator has explicitly
    waived for this upload; they are recorded in the state file.

    ``publish_at`` may be ``None``: the next free 18:30 IST slot is then chosen
    under the state lock. An explicit value is refused when another active
    record already owns that IST date. Returns a result dict describing what
    happened. In dry-run mode (the default) no network or token access occurs.
    Raises ``ScheduleError`` for any preflight failure and
    ``UploadUncertainError`` for an upload whose outcome could not be verified;
    in both cases nothing is retried blindly.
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

    qa_lines = check_qa_evidence(load_work_report(Path(work_report)))
    waived = verify_reviewed_master(master, Path(work_report), frozenset(waived_gates))

    cover_path = folder / "cover.jpg"
    if cover and not cover_path.is_file():
        raise ScheduleError(f"--cover was requested but cover.jpg is missing: {cover_path}")

    master_sha256 = sha256_file(master)

    state_file = Path(state_file)
    lock = _state_lock(state_file)
    try:
        lock.acquire(timeout=STATE_LOCK_TIMEOUT_SECONDS)
    except Timeout as exc:
        raise ScheduleError(
            f"state is locked by another scheduling operation ({state_file}.lock); try again"
        ) from exc
    try:
        state = load_state(state_file)
        key = _record_key(folder)
        existing = state["videos"].get(key)

        # With the shared queue, SQLite is the only source of slot occupancy. The
        # legacy JSON is mirrored into it once (executing runs); a dry run merely
        # reads both so a preview never creates the database.
        slot_state, extra_days = state, None
        if queue_db is not None:
            if execute:
                from backend.publish_queue import PublishQueue as _Queue
                migrate_legacy_state(_Queue(queue_db), lane_states={"Sideplot": Path(state_file)})
                slot_state = {"videos": {}}
            extra_days = occupied_ist_days(queue_db, "Sideplot")

        # Slot choice and the idempotency check share the state lock, so two
        # concurrent runs cannot claim the same IST day.
        if (
            publish_at is None
            and isinstance(existing, Mapping)
            and str(existing.get("status", "")).strip().lower() == "completed"
            and existing.get("master_sha256") == master_sha256
            and _record_ist_day(existing) is not None
        ):
            # An omitted slot means "use the scheduled slot for this same
            # completed file" on reruns, even after its publish time passed.
            publish_at_rfc3339 = str(existing["publish_at"])
            publish_at_dt = _parse_aware_datetime(
                publish_at_rfc3339, what="state publish_at"
            )
            auto_slot = False
            noop = dict(existing)
        elif publish_at is None:
            # The same master already queued/scheduled keeps its slot (SHA-256 duplicate protection).
            prior = active_job_for_sha(queue_db, "Sideplot", master_sha256) if queue_db is not None else None
            publish_at_dt = prior[1] if prior else _choose_daily_publish_at(slot_state, now, extra_days)
            auto_slot = prior is None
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
            if queue_db is not None:
                prior = active_job_for_sha(queue_db, "Sideplot", master_sha256)
                if not (prior and prior[1] == publish_at_dt):  # an idempotent rerun owns its own day
                    _check_same_day_collision(slot_state, key, publish_at_dt, extra_days)

        if queue_db is not None:
            return _schedule_video_with_queue(
                folder=folder,
                master=master,
                master_sha256=master_sha256,
                cover_path=cover_path,
                snippet=snippet,
                publish_at_dt=publish_at_dt,
                publish_at_rfc3339=publish_at_rfc3339,
                work_report=Path(work_report),
                queue_db=Path(queue_db),
                state_file=Path(state_file),
                execute=execute,
                cover=cover,
                expect_channel=expect_channel,
                expect_channel_id=expect_channel_id,
                category_id=category_id,
                token_file=Path(token_file),
                youtube=youtube,
                now=now,
                summary_lines=[
                    f"folder:            {folder}",
                    f"master:            {master} ({master.stat().st_size} bytes, sha256 {master_sha256[:12]}…)",
                    f"title:             {snippet['title']}",
                    f"description:       {len(snippet['description'])} chars (verbatim, rights disclosures preserved)",
                    f"tags:              {len(', '.join(snippet['tags']))} chars",
                    f"publish at:        {publish_at_rfc3339} (UTC)",
                    "privacy:           private (auto-publishes at publishAt)",
                    f"category:          {category_id}",
                    f"expected channel:  {expect_channel!r}" + (f" (id {expect_channel_id!r})" if expect_channel_id else ""),
                    *qa_lines,
                    f"queue database:    {queue_db}",
                ],
            )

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
            _check_same_day_collision(state, key, publish_at_dt)

        summary_lines = [
            f"folder:            {folder}",
            f"master:            {master} ({master.stat().st_size} bytes, sha256 {master_sha256[:12]}…)",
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
            f"expected channel:  {expect_channel!r}" + (f" (id {expect_channel_id!r})" if expect_channel_id else ""),
            *qa_lines,
            f"state file:        {state_file}",
        ]

        if not execute:
            print("DRY RUN - nothing was uploaded or scheduled. Re-run with --execute to proceed.\n")
            for line in summary_lines:
                print(f"  {line}")
            print("\nWould verify the authorized channel, upload privately with publishAt,")
            print("verify the response, and persist the video id to the state file.")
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
        channel = verify_brand_channel(service, expect_channel, expect_channel_id)

        # Persist the uncertain marker BEFORE the upload call. If the process
        # dies anywhere in the upload, the state file says so and no later run
        # will blindly retry or duplicate.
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
        _append_event(record, "upload_started", publish_at=publish_at_rfc3339, **({"waived_gates": waived} if waived else {}))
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
                pass  # marker from before the call still fails closed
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
        print(f"Channel verified: {channel['title']} ({channel['id']}).")
        if thumbnail_result is not None:
            if thumbnail_result.get("ok"):
                print("Custom thumbnail set from cover.jpg.")
            else:
                print(f"Custom thumbnail NOT set: {thumbnail_result.get('error')}")
                print(f"  note: {thumbnail_result.get('note')}")
        print(f"State persisted to {state_file}.")
        return result
    finally:
        lock.release()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="sideplot_youtube_schedule",
        description=(
            "Schedule one already-rendered Sideplot Video_N folder to the official "
            "Sideplot Brand channel as a private upload with publishAt. Without "
            "--execute this is a dry run (local checks only, no network)."
        ),
    )
    parser.add_argument("folder", nargs="?", help="Video_N folder path, or a bare Video_N name with --videos-root")
    parser.add_argument("--publish-at", help="optional RFC 3339 / ISO 8601 timestamp with explicit offset, e.g. 2026-11-21T18:30:00+05:30; omit to claim the next free 18:30 IST day (one active upload per IST date)")
    parser.add_argument("--work-report", type=Path, help="caller-provided work report JSON with QA evidence (build_report.json / qa_report.json); must show QA passed")
    parser.add_argument("--execute", action="store_true", help="actually upload; without this flag the tool only performs local checks")
    parser.add_argument("--waive-gate", action="append", default=[], metavar="GATE", help="operator waiver for one failed production-QA gate (e.g. video.frozen_frames); repeatable; only the named gates are accepted and they are recorded in the state file")
    parser.add_argument("--cover", action="store_true", help="after upload, best-effort set cover.jpg as the custom thumbnail (needs a verified channel)")
    parser.add_argument("--expect-channel", default="Sideplot", help="expected Brand channel title (exact, case-insensitive); default: Sideplot")
    parser.add_argument("--expect-channel-id", default=None, help="expected Brand channel id (exact); overrides --expect-channel")
    parser.add_argument("--category-id", default=DEFAULT_CATEGORY_ID, help="YouTube category id; default: 24 (Entertainment)")
    parser.add_argument("--state-file", type=Path, default=DEFAULT_STATE_PATH, help="durable state file; default: ~/.sideplot_youtube_schedule_state.json")
    parser.add_argument("--queue-db", type=Path, default=DEFAULT_QUEUE_PATH, help="shared SQLite publish queue; default: ~/.publish_queue.sqlite3")
    parser.add_argument("--token-file", type=Path, default=DEFAULT_TOKEN_PATH, help="schedule token file; default: ~/.sideplot_youtube_schedule_token.json")
    parser.add_argument("--videos-root", type=Path, default=None, help="root used to resolve a bare Video_N folder name (or SIDEPLOT_VIDEOS_DIR)")
    parser.add_argument("--auth", action="store_true", help="one-time OAuth flow: create/refresh the schedule token (youtube.upload + youtube.readonly), then exit")
    parser.add_argument("--clear-uncertain", action="store_true", help="after manual verification of an uncertain upload, mark the record abandoned so scheduling can proceed; deletes nothing")
    args = parser.parse_args(argv)

    try:
        if args.auth:
            authorize(Path(args.token_file))
            return 0

        if not args.folder:
            parser.error("folder is required unless --auth is used")

        folder = _resolve_folder(args.folder, args.videos_root)

        if args.clear_uncertain:
            clear_uncertain(Path(args.state_file), folder)
            return 0

        if not args.work_report:
            parser.error("--work-report is required")

        schedule_video(
            args.folder,
            args.publish_at,
            args.work_report,
            execute=args.execute,
            cover=args.cover,
            waived_gates=tuple(args.waive_gate),
            expect_channel=args.expect_channel,
            expect_channel_id=args.expect_channel_id,
            category_id=args.category_id,
            state_file=Path(args.state_file),
            queue_db=Path(args.queue_db),
            token_file=Path(args.token_file),
            videos_root=Path(args.videos_root) if args.videos_root else None,
        )
        return 0
    except UploadUncertainError as exc:
        print(f"\nUPLOAD OUTCOME UNKNOWN - manual recovery required.\n{exc}", file=sys.stderr)
        print("State file was left fail-closed; do NOT retry the upload.", file=sys.stderr)
        return 2
    except ScheduleError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted. If the upload was in flight, the state file fails closed; check YouTube Studio.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
