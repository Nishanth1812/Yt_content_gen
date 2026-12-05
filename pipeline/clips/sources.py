"""Intake, validation and acquisition of user-supplied clip sources.

Only exact YouTube watch, Shorts and youtu.be links are accepted.  Acquisition
happens in a private staging directory and a validated copy is cached under the
run's working directory with a provenance record.  A creator-supplied local copy
can replace YouTube access through the ``--source-files`` JSON map.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import stat
import tempfile
import urllib.parse
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ..artifacts import atomic_write_json, file_hash
from ..clipnova.download import (
    DownloadError,
    download_youtube_video,
    fetch_youtube_metadata,
)
from ..render.ffmpeg_renderer import probe_video

__all__ = [
    "MAX_SOURCE_BYTES",
    "MAX_SOURCE_SECONDS",
    "SourceBatch",
    "SourceError",
    "SourceMedia",
    "SourceRequest",
    "acquire_source",
    "apply_source_files",
    "canonical_video_id",
    "read_sources",
    "source_request",
]


#: Explicit operational limits (the pilot's 7439s source needs a 3 hour cap).
MAX_SOURCE_SECONDS = 3 * 60 * 60
MAX_SOURCE_BYTES = 2 * 1024 ** 3

_CANONICAL_URL = "https://www.youtube.com/watch?v={}"
_ALLOWED_HOSTS = frozenset(
    {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "www.youtu.be"}
)
_SHORT_HOSTS = frozenset({"youtu.be", "www.youtu.be"})
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_KINDS = frozenset({"gaming", "non-gaming"})
_MEDIA_SUFFIXES = frozenset({".mp4", ".mov", ".mkv", ".webm", ".m4v"})


class SourceError(RuntimeError):
    """A rejected URL, source-file entry or acquisition failure."""


@dataclass(frozen=True)
class SourceRequest:
    """One canonical video the user asked to process."""

    video_id: str
    url: str
    kind: str | None = None
    local_path: Path | None = None
    creator: str | None = None
    title: str | None = None


@dataclass(frozen=True)
class SourceMedia:
    """A validated media file plus the provenance needed to credit it."""

    video_id: str
    url: str
    creator: str
    title: str
    kind: str
    path: Path
    duration_seconds: float
    has_audio: bool
    sha256: str


@dataclass(frozen=True)
class SourceBatch:
    """A canonicalized request list and the lines that were rejected."""

    requests: tuple[SourceRequest, ...]
    errors: tuple[str, ...]


# --------------------------------------------------------------------------- #
# Intake
# --------------------------------------------------------------------------- #


def canonical_video_id(url: str) -> str:
    """Return the canonical 11-character YouTube video ID for ``url``.

    Playlist parameters and fragments are ignored; playlist-only links,
    lookalike hosts, user info, unusual ports and malformed IDs are rejected.
    """
    if not isinstance(url, str) or not url.strip():
        raise SourceError("empty video URL")
    try:
        parsed = urllib.parse.urlsplit(url.strip())
    except ValueError as exc:
        raise SourceError(f"malformed video URL: {url!r}") from exc
    if parsed.scheme.lower() not in {"http", "https"}:
        raise SourceError(f"not an http(s) YouTube URL: {url}")
    if parsed.username is not None or parsed.password is not None:
        raise SourceError(f"video URL must not contain user info: {url}")
    try:
        port = parsed.port
    except ValueError as exc:
        raise SourceError(f"invalid port in video URL: {url}") from exc
    if port not in (None, 80, 443):
        raise SourceError(f"unusual port in video URL: {url}")
    host = (parsed.hostname or "").lower()
    if host not in _ALLOWED_HOSTS:
        raise SourceError(f"unsupported video host in URL: {url}")

    path = (parsed.path or "").rstrip("/") or "/"
    lowered = path.lower()
    if lowered == "/watch":
        values = urllib.parse.parse_qs(parsed.query, keep_blank_values=True).get("v")
        if not values or len(values) != 1:
            raise SourceError(f"watch URL needs exactly one v parameter: {url}")
        video_id = values[0]
    elif lowered.startswith("/shorts/"):
        tail = path[len("/shorts/"):]
        if not tail or "/" in tail:
            raise SourceError(f"malformed Shorts URL: {url}")
        video_id = tail
    elif host in _SHORT_HOSTS:
        tail = path.lstrip("/")
        if not tail or "/" in tail:
            raise SourceError(f"malformed youtu.be URL: {url}")
        video_id = tail
    else:
        raise SourceError(f"only watch, Shorts and youtu.be URLs are accepted: {url}")

    if not _VIDEO_ID_RE.fullmatch(video_id):
        raise SourceError(f"malformed YouTube video ID: {video_id!r}")
    return video_id


def source_request(url: str, kind: str | None = None) -> SourceRequest:
    """Canonicalize one URL and attach an optional editorial kind override."""
    video_id = canonical_video_id(url)
    normalized_kind: str | None = None
    if kind is not None:
        normalized_kind = str(kind).strip().lower()
        if normalized_kind not in _KINDS:
            raise SourceError(
                f"invalid kind {kind!r}; use 'gaming' or 'non-gaming'"
            )
    return SourceRequest(
        video_id=video_id,
        url=_CANONICAL_URL.format(video_id),
        kind=normalized_kind,
    )


def read_sources(list_path: Path) -> SourceBatch:
    """Read a UTF-8 URL list, keeping valid lines and reporting the bad ones."""
    path = Path(list_path).expanduser().resolve()
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise SourceError(f"could not read source list '{path}': {exc}") from exc

    requests: list[SourceRequest] = []
    errors: list[str] = []
    seen: set[str] = set()
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) > 2:
            errors.append(
                f"line {number}: expected a URL and one optional kind after a tab"
            )
            continue
        url_text = parts[0].strip()
        kind_text = parts[1].strip() if len(parts) == 2 else None
        try:
            request = source_request(url_text, kind_text or None)
        except SourceError as exc:
            errors.append(f"line {number}: {exc}")
            continue
        if request.video_id in seen:
            continue
        seen.add(request.video_id)
        requests.append(request)
    return SourceBatch(tuple(requests), tuple(errors))


def apply_source_files(
    requests: Iterable[SourceRequest], map_path: Path | None
) -> tuple[SourceRequest, ...]:
    """Attach creator-provided local copies and attribution from a JSON map."""
    items = tuple(requests)
    if map_path is None:
        return items
    path = Path(map_path).expanduser().resolve()
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise SourceError(f"could not read source-file map '{path}': {exc}") from exc
    except json.JSONDecodeError as exc:
        raise SourceError(f"invalid source-file map '{path}': {exc}") from exc
    if not isinstance(payload, dict):
        raise SourceError(f"source-file map '{path}' must be a JSON object")

    updated: list[SourceRequest] = []
    for request in items:
        entry = payload.get(request.video_id)
        if entry is None:
            updated.append(request)
            continue
        if not isinstance(entry, Mapping):
            raise SourceError(f"{request.video_id}: source-file entry must be an object")
        raw_path = entry.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise SourceError(f"{request.video_id}: source-file entry needs a 'path'")
        local = Path(raw_path).expanduser()
        if not local.is_absolute():
            local = path.parent / local
        local = local.resolve()
        _validate_local_path(request.video_id, local)
        creator = entry.get("creator")
        title = entry.get("title")
        updated.append(
            replace(
                request,
                local_path=local,
                creator=request.creator or (_as_text(creator) or None),
                title=request.title or (_as_text(title) or None),
            )
        )
    return tuple(updated)


# --------------------------------------------------------------------------- #
# Acquisition
# --------------------------------------------------------------------------- #


def acquire_source(source: SourceRequest, work_dir: Path) -> SourceMedia:
    """Validate and acquire one source, reusing only hash-validated artifacts."""
    root = Path(work_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    state_dir = root / "sources" / source.video_id
    state_dir.mkdir(parents=True, exist_ok=True)
    record_path = state_dir / "provenance.json"
    record = _load_record(record_path)

    if source.local_path is not None:
        return _acquire_local(source, state_dir, record_path, record)
    return _acquire_remote(source, root, state_dir, record_path, record)


def _acquire_local(
    source: SourceRequest,
    state_dir: Path,
    record_path: Path,
    record: dict[str, Any] | None,
) -> SourceMedia:
    path = Path(source.local_path).expanduser().resolve()
    size = _validate_local_path(source.video_id, path)
    digest = file_hash(path)
    previous = record if record and record.get("source_type") == "local" else None

    if (
        previous
        and previous.get("status") == "validated"
        and previous.get("sha256") == digest
        and previous.get("local_path") == str(path)
    ):
        return _media_from_record(previous, path, kind=source.kind)

    probe = _probe_media(source.video_id, path, size)
    category = _as_text(previous.get("category")) if previous else None
    payload = _record(
        source,
        source_type="local",
        status="validated",
        creator=source.creator or (_as_text(previous.get("creator")) if previous else None) or path.stem,
        title=source.title or (_as_text(previous.get("title")) if previous else None) or path.stem,
        category=category,
        kind=_resolve_kind(source.kind, category),
        sha256=digest,
        duration_seconds=probe["duration_seconds"],
        has_audio=probe["has_audio"],
        size_bytes=size,
        media_path=str(path),
        local_path=str(path),
    )
    atomic_write_json(record_path, payload)
    return _media_from_record(payload, path)


def _acquire_remote(
    source: SourceRequest,
    root: Path,
    state_dir: Path,
    record_path: Path,
    record: dict[str, Any] | None,
) -> SourceMedia:
    cached = state_dir / "media.mp4"
    if (
        record
        and record.get("source_type") == "youtube"
        and record.get("status") == "validated"
        and record.get("sha256")
        and cached.is_file()
        and file_hash(cached) == str(record["sha256"])
    ):
        return _media_from_record(record, cached, kind=source.kind)

    staging = Path(tempfile.mkdtemp(prefix=f".stage-{source.video_id}-", dir=root))
    try:
        _restrict_permissions(staging)
        try:
            info = fetch_youtube_metadata(source.url)
        except DownloadError as exc:
            raise SourceError(
                f"{source.video_id}: {exc}. Supply a local copy with --source-files."
            ) from exc
        if not isinstance(info, dict):
            raise SourceError(f"{source.video_id}: no metadata returned for {source.url}")

        returned_id = _as_text(info.get("id"))
        if returned_id != source.video_id:
            raise SourceError(
                f"{source.video_id}: YouTube returned video ID {returned_id!r} "
                f"for a request for {source.video_id!r}"
            )
        live_status = _as_text(info.get("live_status")).lower()
        if live_status in {"live", "is_live", "is_upcoming"} or info.get("is_live") is True:
            raise SourceError(f"{source.video_id}: live or upcoming streams are not supported")

        duration_hint = _finite_float(info.get("duration"))
        if duration_hint is not None and duration_hint > MAX_SOURCE_SECONDS:
            raise SourceError(
                f"{source.video_id}: source is longer than the 3 hour limit "
                f"({duration_hint:.0f}s)"
            )

        category = _category_of(info)
        creator = source.creator or _creator_of(info)
        title = source.title or _as_text(info.get("title"))
        # Write metadata before downloading so attribution survives a media failure.
        pending = _record(
            source,
            source_type="youtube",
            status="metadata",
            creator=creator,
            title=title,
            category=category,
            kind=_resolve_kind(source.kind, category),
            sha256=None,
            duration_seconds=duration_hint,
            has_audio=None,
            size_bytes=None,
            media_path=None,
        )
        atomic_write_json(record_path, pending)

        try:
            downloaded = download_youtube_video(
                source.url, staging, source.video_id, info=info, max_bytes=MAX_SOURCE_BYTES
            )
        except DownloadError as exc:
            raise SourceError(
                f"{source.video_id}: {exc}. Supply a local copy with --source-files."
            ) from exc
        path = Path(downloaded).resolve()
        if staging not in path.parents:
            raise SourceError(
                f"{source.video_id}: downloader returned a file outside private staging"
            )
        size = _validate_local_path(source.video_id, path)
        staged_bytes = sum(
            item.stat().st_size for item in staging.rglob("*") if item.is_file()
        )
        if staged_bytes > MAX_SOURCE_BYTES:
            raise SourceError(
                f"{source.video_id}: staged download exceeds the 2 GiB limit "
                f"({staged_bytes} bytes)"
            )

        probe = _probe_media(source.video_id, path, size)
        digest = file_hash(path)
        os.replace(path, cached)
        payload = _record(
            source,
            source_type="youtube",
            status="validated",
            creator=creator,
            title=title,
            category=category,
            kind=_resolve_kind(source.kind, category),
            sha256=digest,
            duration_seconds=probe["duration_seconds"],
            has_audio=probe["has_audio"],
            size_bytes=size,
            media_path=cached.name,
        )
        atomic_write_json(record_path, payload)
        return _media_from_record(payload, cached)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _validate_local_path(video_id: str, path: Path) -> int:
    if not path.is_file():
        raise SourceError(f"{video_id}: local copy not found: {path}")
    if path.suffix.lower() not in _MEDIA_SUFFIXES:
        raise SourceError(
            f"{video_id}: local copy must be a media file "
            f"({', '.join(sorted(_MEDIA_SUFFIXES))}): {path}"
        )
    size = path.stat().st_size
    if size <= 0:
        raise SourceError(f"{video_id}: local copy is empty: {path}")
    if size > MAX_SOURCE_BYTES:
        raise SourceError(
            f"{video_id}: media exceeds the 2 GiB limit ({size} bytes): {path}"
        )
    return size


def _probe_media(video_id: str, path: Path, size: int) -> dict[str, Any]:
    try:
        probe = probe_video(path)
    except Exception as exc:
        raise SourceError(f"{video_id}: could not probe media: {exc}") from exc
    duration = _finite_float(probe.get("duration_seconds"))
    if duration is None or duration <= 0.0:
        raise SourceError(
            f"{video_id}: media has no finite duration (partial or invalid download)"
        )
    if duration > MAX_SOURCE_SECONDS:
        raise SourceError(
            f"{video_id}: media duration {duration:.0f}s exceeds the 3 hour limit"
        )
    if int(probe.get("width") or 0) <= 0 or int(probe.get("height") or 0) <= 0:
        raise SourceError(f"{video_id}: media has no valid video stream")
    if size > MAX_SOURCE_BYTES:
        raise SourceError(
            f"{video_id}: media exceeds the 2 GiB limit ({size} bytes)"
        )
    return {"duration_seconds": duration, "has_audio": bool(probe.get("has_audio"))}


def _load_record(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) and payload.get("schema_version") == 1 else None


def _record(
    source: SourceRequest,
    *,
    source_type: str,
    status: str,
    creator: str,
    title: str,
    category: str | None,
    kind: str,
    sha256: str | None,
    duration_seconds: float | None,
    has_audio: bool | None,
    size_bytes: int | None,
    media_path: str | None,
    local_path: str | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "video_id": source.video_id,
        "url": source.url,
        "source_type": source_type,
        "status": status,
        "creator": creator,
        "title": title,
        "category": category,
        "kind": kind,
        "sha256": sha256,
        "duration_seconds": duration_seconds,
        "has_audio": has_audio,
        "size_bytes": size_bytes,
        "media_path": media_path,
        "local_path": local_path,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }


def _media_from_record(
    record: dict[str, Any], path: Path, *, kind: str | None = None
) -> SourceMedia:
    return SourceMedia(
        video_id=str(record["video_id"]),
        url=str(record["url"]),
        creator=_as_text(record.get("creator")),
        title=_as_text(record.get("title")),
        kind=kind or _as_text(record.get("kind")) or "unclassified",
        path=path,
        duration_seconds=float(record["duration_seconds"]),
        has_audio=bool(record.get("has_audio")),
        sha256=str(record["sha256"]),
    )


def _category_of(info: Mapping[str, Any]) -> str | None:
    categories = info.get("categories")
    if isinstance(categories, Sequence) and not isinstance(categories, (str, bytes)):
        joined = "; ".join(
            _as_text(item) for item in categories if _as_text(item)
        )
        return joined or None
    return _as_text(categories) or _as_text(info.get("category")) or None


def _creator_of(info: Mapping[str, Any]) -> str:
    for key in ("uploader", "channel", "creator"):
        value = _as_text(info.get(key))
        if value:
            return value
    return ""


def _resolve_kind(override: str | None, category: str | None) -> str:
    if override in _KINDS:
        return str(override)
    if category and any(
        part.strip().lower() == "gaming" for part in re.split(r"[;,]", category)
    ):
        return "gaming"
    return "unclassified"


def _finite_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _as_text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _restrict_permissions(path: Path) -> None:
    """Best-effort private permissions; Windows ignores most Posix mode bits."""
    try:
        path.chmod(stat.S_IRWXU)
    except OSError:
        pass
