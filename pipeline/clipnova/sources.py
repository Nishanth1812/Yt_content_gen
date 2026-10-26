"""Read the list of clip URLs the user wants to process.

Input is a plain text file with one URL per line (blank lines and ``#``
comments are ignored). No rights metadata is required or checked.
"""

from __future__ import annotations

import re
from pathlib import Path

from .models import ClipSource


class ClipListError(ValueError):
    """Raised when the URL list cannot be interpreted."""


_URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip(".-")
    return slug[:80] or "clip"


def _clip_id_from_url(url: str, index: int) -> str:
    without_query = url.split("?", 1)[0].rstrip("/")
    tail = without_query.rsplit("/", 1)[-1]
    if not tail or tail.endswith((".mp4", ".webm", ".mov", ".mkv", ".m4v")):
        tail = ""
    base = _slugify(tail) if tail else f"clip-{index + 1:03d}"
    return base


def load_clip_list(path: Path, allow_local_paths: bool = False) -> list[ClipSource]:
    """Load one clip per line into ``ClipSource`` entries.

    Args:
        path: Plain text file with one URL per line.
        allow_local_paths: When True, accept local file paths in addition to
            http(s) URLs (useful for mixing on-disk clips with downloads).

    Returns:
        A list of ``ClipSource`` entries with derived ``clip_id`` values.

    Raises:
        ClipListError: when the file cannot be read or a line is not usable.
    """
    path = Path(path).expanduser().resolve()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ClipListError(f"Could not read clip list '{path}': {exc}") from exc

    sources: list[ClipSource] = []
    seen: set[str] = set()
    for index, raw in enumerate(lines):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if allow_local_paths and not _URL_RE.match(line):
            candidate = Path(line).expanduser()
            if not candidate.is_absolute():
                candidate = path.parent / candidate
            if not candidate.exists():
                raise ClipListError(f"line {index + 1}: file does not exist: {candidate}")
            clip_id = _slugify(candidate.stem or "clip")
            if clip_id in seen:
                clip_id = f"{clip_id}-{index + 1:03d}"
            seen.add(clip_id)
            sources.append(
                ClipSource(clip_id=clip_id, local_path=candidate.resolve(), title=candidate.stem)
            )
            continue
        if not _URL_RE.match(line):
            raise ClipListError(f"line {index + 1}: not an http(s) URL: {line}")
        clip_id = _clip_id_from_url(line, index)
        if clip_id in seen:
            clip_id = f"{clip_id}-{index + 1:03d}"
        seen.add(clip_id)
        sources.append(
            ClipSource(clip_id=clip_id, download_url=line, title=clip_id.replace("-", " "))
        )
    if not sources:
        raise ClipListError(f"no usable clip URLs found in '{path}'")
    return sources
