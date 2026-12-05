"""Verified media probing and downloading shared by the Sideplot stages.

The Sideplot package path is the only caller that must resolve remote media
under the same rules regardless of which stage requested it, so the helpers
live here instead of inside the render runner.
"""

from __future__ import annotations

import ipaddress
import json
import socket
import tempfile
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from core.subprocess_runner import RunResult, SubprocessFailed, SubprocessTimeout, run_checked

MAX_DOWNLOAD_BYTES = 500 * 1024 * 1024
MAX_REDIRECTS = 6
DOWNLOAD_TIMEOUT_SECONDS = 30
# Wikimedia and other media hosts reject anonymous clients outright.
DOWNLOAD_USER_AGENT = "SideplotShorts/1.0 (vertical documentary research pipeline)"


def _media_failure(error: SubprocessFailed | SubprocessTimeout) -> RuntimeError:
    """HEAD's exception contract: callers catch RuntimeError("Command failed (...)")."""
    code = error.returncode if isinstance(error, SubprocessFailed) else "timeout"
    return RuntimeError(f"Command failed ({code}) [{error.label}]: {error.stderr_tail[-1600:]}")


def run_command(command: list[str], *, timeout: int = 600) -> subprocess.CompletedProcess[str]:
    """Run a bounded media command; failures raise RuntimeError with the stderr tail."""
    try:
        result = run_checked(command, timeout_s=timeout, label="media command")
    except (SubprocessFailed, SubprocessTimeout) as exc:
        raise _media_failure(exc) from exc
    return subprocess.CompletedProcess(command, result.returncode, result.stdout, result.stderr_tail)


def run_command_bytes(command: list[str], *, timeout: int = 600) -> bytes:
    """Capture binary ffmpeg output in a temporary file."""
    if not command or command[-1] not in ("-", "pipe:1"):
        raise ValueError("binary media command must write to stdout")
    with tempfile.TemporaryDirectory() as temp_dir:
        output = Path(temp_dir) / "output"
        try:
            run_checked([*command[:-1], str(output)], timeout_s=timeout, label="binary media command")
        except (SubprocessFailed, SubprocessTimeout) as exc:
            raise _media_failure(exc) from exc
        return output.read_bytes()


def probe_media(path: str | Path) -> dict[str, Any]:
    """Return the decoded stream facts the timeline and QA stages depend on."""
    result = run_command(
        ["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-show_format", "-of", "json", str(path)]
    )
    info = json.loads(result.stdout)
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    numerator, _, denominator = str(video.get("avg_frame_rate", "0/1")).partition("/")
    fps = float(numerator or 0) / max(float(denominator or 1), 1.0)
    return {
        "width": int(video.get("width", 0)), "height": int(video.get("height", 0)),
        "fps": fps, "duration_seconds": float(info.get("format", {}).get("duration", 0)),
        "video_duration_seconds": float(video.get("duration", info.get("format", {}).get("duration", 0))),
        "video_frames": int(video.get("nb_read_frames", video.get("nb_frames", 0)) or 0),
        "video_codec": video.get("codec_name", ""), "audio_codec": audio.get("codec_name", ""),
        "audio_present": bool(audio),
    }


def public_https(url: str) -> None:
    """Reject non-HTTPS URLs and any host that resolves to a private address."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Asset URL must use HTTPS")
    for result in socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM):
        address = result[4][0].split("%", 1)[0]
        if not ipaddress.ip_address(address).is_global:
            raise ValueError("Asset URL resolves to a non-public address")


def manifest_url(url: str) -> str:
    """Strip query and fragment so signed URLs never reach a manifest."""
    parsed = urllib.parse.urlparse(url)
    return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", "", ""))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def download_verified_url(url: str, destination: Path, *, headers: dict[str, str] | None = None) -> None:
    """Download to a partial file, re-checking every redirect hop, then rename."""
    temp = destination.with_suffix(destination.suffix + ".partial")
    destination.parent.mkdir(parents=True, exist_ok=True)
    request_headers = {"User-Agent": DOWNLOAD_USER_AGENT, **(headers or {})}
    try:
        opener = urllib.request.build_opener(_NoRedirect)
        for _ in range(MAX_REDIRECTS):
            public_https(url)
            request = urllib.request.Request(url, headers=request_headers)
            try:
                response = opener.open(request, timeout=DOWNLOAD_TIMEOUT_SECONDS)
            except urllib.error.HTTPError as error:
                if error.code in {301, 302, 303, 307, 308} and error.headers.get("Location"):
                    url = urllib.parse.urljoin(url, error.headers["Location"])
                    continue
                raise RuntimeError(f"Asset download returned HTTP {error.code}") from error
            with response, temp.open("wb") as output:
                total = 0
                while chunk := response.read(1024 * 1024):
                    total += len(chunk)
                    if total > MAX_DOWNLOAD_BYTES:
                        raise RuntimeError("Asset download exceeds the 500 MiB limit")
                    output.write(chunk)
            if total == 0:
                # A zero-byte body is never usable media, and keeping it would
                # poison the cache for every later run.
                raise RuntimeError("Asset download returned no data")
            break
        else:
            raise RuntimeError("Asset download exceeded redirect limit")
        temp.replace(destination)
    finally:
        temp.unlink(missing_ok=True)
