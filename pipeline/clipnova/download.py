"""ClipNova direct clip downloading from manifest URLs.

Uses yt-dlp when available (YouTube, Twitch, and most social platforms) and
falls back to a plain HTTP GET for direct media file URLs. Downloads land in
the Incoming directory before the existing staging service hashes and
promotes them.
"""

from __future__ import annotations

import os
import re
import tempfile
import urllib.request
from pathlib import Path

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


def _dlp_download(url: str, destination_dir: Path, clip_id: str) -> Path:
    """Download via yt-dlp with format preferences and a clip marker."""
    try:
        import yt_dlp
    except ImportError as exc:  # pragma: no cover - guarded at call site
        raise DownloadError(f"{clip_id}: yt-dlp is required for platform URLs") from exc

    output_template = str(destination_dir / f"{clip_id}.%(ext)s")
    options = {
        "format": "bv*[height<=1080]+ba/b[height<=1080]/best",
        "merge_output_format": "mp4",
        "outtmpl": output_template,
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