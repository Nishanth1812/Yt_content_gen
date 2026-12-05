"""ClipNova direct clip downloading from manifest URLs.

Uses yt-dlp when available (YouTube, Twitch, and most social platforms) and
falls back to a plain HTTP GET for direct media file URLs. Downloads land in
the Incoming directory before the existing staging service hashes and
promotes them.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .models import ClipSource

_SUPPORTED_EXTENSIONS = frozenset({".mp4", ".mov", ".mkv", ".webm", ".m4v"})
_PLATFORM_HINT = re.compile(
    r"(youtube\.com|youtu\.be|twitch\.tv|twitter\.com|/x\.com|tiktok\.com|"
    r"instagram\.com|kick\.com|vimeo\.com|dailymotion\.com|reddit\.com)",
    re.IGNORECASE,
)


class DownloadError(RuntimeError):
    """Raised when a clip cannot be fetched from its download URL."""


def is_direct_file_url(url: str) -> bool:
    """Return True when the URL points straight at a media file."""
    lowered = url.lower().split("?", 1)[0]
    return lowered.rstrip("/").endswith(tuple(_SUPPORTED_EXTENSIONS))


def _http_download(url: str, destination: Path) -> Path:
    """Download a direct media URL with a modest size guard."""
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=120) as response:
        total = 0
        with destination.open("wb") as handle:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                handle.write(chunk)
                total += len(chunk)
                if total > 2 * 1024 * 1024 * 1024:
                    raise DownloadError(
                        f"{url}: download exceeded 2 GiB safety limit"
                    )
    return destination


def _youtube_dlp_options(output_template: str | None = None) -> dict:
    """Shared yt-dlp options for YouTube acquisition and metadata reads."""
    options: dict[str, object] = {
        "format": "bv*[height<=1080]+ba/b[height<=1080]/best",
        "merge_output_format": "mp4",
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "max_filesize": 2 * 1024 * 1024 * 1024,
        "retries": 5,
        "fragment_retries": 5,
        "socket_timeout": 30,
        "http_headers": {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        },
        "extractor_args": {
            "youtube": {
                "player_client": ["android", "tv", "web"],
            }
        },
        "concurrent_fragment_downloads": 4,
    }
    if output_template is not None:
        options["outtmpl"] = output_template
    return options


def _load_yt_dlp(clip_id: str | None = None):
    try:
        import yt_dlp
    except ImportError as exc:  # pragma: no cover - guarded at call site
        label = f"{clip_id}: " if clip_id else ""
        raise DownloadError(f"{label}yt-dlp is required for platform URLs") from exc
    return yt_dlp


def _clips_youtube_options(output_template: str | None = None) -> dict:
    options = _youtube_dlp_options(output_template)
    # Let yt-dlp select current YouTube clients for this source-driven workflow.
    options.pop("extractor_args")
    options.pop("http_headers")
    if shutil.which("node"):
        options["js_runtimes"] = {"node": {}, "deno": {}}
    return options


def fetch_youtube_metadata(url: str) -> dict:
    """Read one video's metadata without downloading any media bytes."""
    yt_dlp = _load_yt_dlp()
    options = _clips_youtube_options()
    options["skip_download"] = True
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:
        raise DownloadError(f"could not read YouTube metadata for {url}: {exc}") from exc
    if not isinstance(info, dict):
        raise DownloadError(f"no metadata found at {url}")
    return info


#: Preferred rendition first, then known smaller renditions for long sources.
_FORMAT_LADDER: tuple[tuple[str, int], ...] = (
    ("bv*[height<=1080]+ba/b[height<=1080]/bv*[height<=1080]", 1080),
    ("bv*[height<=720]+ba/b[height<=720]/bv*[height<=720]", 720),
    ("bv*[height<=480]+ba/b[height<=480]/bv*[height<=480]", 480),
)


def _format_size(value: Any) -> int | None:
    try:
        size = int(value)
    except (TypeError, ValueError):
        return None
    return size if size > 0 else None


def select_youtube_format(
    info: Mapping[str, Any] | None, max_bytes: int
) -> str | None:
    """Pick a smaller known rendition when the preferred one will not fit.

    Uses yt-dlp's per-format size estimates from the metadata call, so the
    fallback happens *before* any media bytes are downloaded.  Returns None
    when there is no usable estimate (the caller then keeps its default).
    """
    if not info:
        return None
    try:
        long_source = float(info.get("duration") or 0.0) > 2 * 60 * 60
    except (TypeError, ValueError):
        long_source = False
    fallback = _FORMAT_LADDER[1][0] if long_source else None
    formats = info.get("formats")
    if not isinstance(formats, (list, tuple)):
        return fallback
    videos: list[tuple[int, int]] = []
    audio: list[int] = []
    for fmt in formats:
        if not isinstance(fmt, Mapping):
            continue
        size = _format_size(fmt.get("filesize"))
        if size is None:
            size = _format_size(fmt.get("filesize_approx"))
        if size is None:
            continue
        video_codec = str(fmt.get("vcodec") or "").lower()
        audio_codec = str(fmt.get("acodec") or "").lower()
        if video_codec not in ("", "none"):
            try:
                height = int(fmt.get("height") or 0)
            except (TypeError, ValueError):
                height = 0
            videos.append((height, size))
        elif audio_codec not in ("", "none"):
            audio.append(size)
    if not videos:
        return fallback
    audio_bytes = max(audio) if audio else 0
    for spec, ceiling in _FORMAT_LADDER:
        sizes = [size for height, size in videos if 0 < height <= ceiling]
        if sizes and min(sizes) + audio_bytes <= max_bytes:
            # Apply the remaining budget to each rendition at this ceiling.
            # Unknown sizes may still be attempted under the progress guard.
            remaining = max_bytes - audio_bytes
            if max(sizes) + audio_bytes <= max_bytes:
                return spec
            if any(height == ceiling or ceiling - 24 <= height <= ceiling
                   for height, size in videos if size <= remaining):
                return spec.replace(
                    f"height<={ceiling}]",
                    f"height<={ceiling}][filesize<=?{remaining}][filesize_approx<=?{remaining}]",
                )
    return fallback


def download_youtube_video(
    url: str,
    destination_dir: Path,
    video_id: str,
    *,
    info: Mapping[str, Any] | None = None,
    max_bytes: int = 2 * 1024 * 1024 * 1024,
) -> Path:
    """Download exactly one YouTube video into ``destination_dir``."""
    yt_dlp = _load_yt_dlp()
    destination = Path(destination_dir)
    destination.mkdir(parents=True, exist_ok=True)
    options = _clips_youtube_options(str(destination / f"{video_id}.%(ext)s"))
    chosen = select_youtube_format(info, max_bytes)
    options["format"] = chosen or _FORMAT_LADDER[0][0]
    options["max_filesize"] = max_bytes
    received: dict[str, int] = {}

    def check_budget(update: Mapping[str, Any]) -> None:
        filename = update.get("filename")
        size = update.get("downloaded_bytes")
        if filename and isinstance(size, int):
            key = str(filename)
            received[key] = max(received.get(key, 0), size)
            if sum(received.values()) > max_bytes:
                raise DownloadError(f"{video_id}: combined video and audio exceed the download budget")

    options["progress_hooks"] = [check_budget]
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=True)
            if not isinstance(info, dict) or info.get("id") != video_id:
                raise DownloadError(f"{video_id}: YouTube did not return the requested video")
            path = Path(ydl.prepare_filename(info))
            final_candidates = (destination / f"{video_id}.mp4", path)
            for candidate in final_candidates:
                if candidate.stem == video_id and candidate.is_file() and candidate.stat().st_size > 0:
                    return candidate
            raise DownloadError(f"{video_id}: no complete media file was produced")
    except DownloadError:
        raise
    except Exception as exc:
        raise DownloadError(f"{video_id}: yt-dlp failed for {url}: {exc}") from exc


def _dlp_download(url: str, destination_dir: Path, clip_id: str) -> Path:
    """Download via yt-dlp with format preferences and a clip marker."""
    yt_dlp = _load_yt_dlp(clip_id)

    output_template = str(destination_dir / f"{clip_id}.%(ext)s")
    options = _youtube_dlp_options(output_template)
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=True)
            if info is None:
                raise DownloadError(f"{clip_id}: no media found at {url}")
            path = Path(ydl.prepare_filename(info))
            if not path.exists():
                path = _first_media_file(destination_dir, clip_id)
            return path
    except DownloadError:
        raise
    except Exception as exc:
        raise DownloadError(f"{clip_id}: yt-dlp failed for {url}: {exc}") from exc


def _first_media_file(destination_dir: Path, clip_id: str) -> Path:
    """Find the downloaded media file after a yt-dlp download."""
    for candidate in sorted(destination_dir.iterdir()):
        if candidate.suffix.lower() in _SUPPORTED_EXTENSIONS and (
            clip_id in candidate.stem or candidate.stem == clip_id
        ):
            return candidate
    raise DownloadError(f"{clip_id}: yt-dlp reported success but no media file was found")


def download_clip(source: ClipSource, destination_dir: Path) -> Path:
    """Download one manifest clip into ``destination_dir``.

    Args:
        source: Manifest entry with ``download_url`` populated.
        destination_dir: Where the raw download should land (Incoming).

    Returns:
        Path to the downloaded media file.

    Raises:
        DownloadError: when the clip cannot be fetched or is unusable.
    """
    if not source.needs_download:
        raise DownloadError(f"{source.clip_id}: no download_url set")

    destination = Path(destination_dir).expanduser().resolve()
    destination.mkdir(parents=True, exist_ok=True)

    url = source.download_url
    if is_direct_file_url(url):
        suffix = Path(url.split("?", 1)[0]).suffix.lower() or ".mp4"
        target = destination / f"{source.clip_id}{suffix}"
        with tempfile.NamedTemporaryFile(
            suffix=suffix, prefix=f".{source.clip_id}.", dir=destination, delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
        try:
            _http_download(url, temporary_path)
            if temporary_path.stat().st_size == 0:
                raise DownloadError(f"{source.clip_id}: downloaded file is empty")
            os.replace(temporary_path, target)
        except Exception:
            temporary_path.unlink(missing_ok=True)
            raise
        return target

    if _PLATFORM_HINT.search(url):
        return _dlp_download(url, destination, source.clip_id)

    # Generic fallback: try a plain HTTP GET for any URL that serves media.
    target = destination / f"{source.clip_id}.mp4"
    if target.exists():
        return target
    with tempfile.NamedTemporaryFile(
        suffix=".mp4", prefix=f".{source.clip_id}.", dir=destination, delete=False
    ) as temporary:
        temporary_path = Path(temporary.name)
    try:
        _http_download(url, temporary_path)
        if temporary_path.stat().st_size == 0:
            raise DownloadError(f"{source.clip_id}: downloaded file is empty")
        os.replace(temporary_path, target)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise
    return target
