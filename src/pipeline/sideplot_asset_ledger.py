"""Cross-video asset ledger: stops the same stock footage repeating video to video.

One JSON file in the shared cache root records every accepted asset (provider
identity, sha256 and a perceptual hash). A new build treats entries inside the
cooldown window as already used, so it must pick different footage.
"""

from __future__ import annotations

import io
import json
import time
from pathlib import Path
from typing import Any

from pipeline.artifacts import atomic_write_json

COOLDOWN_DAYS = 21
PHASH_MAX_DISTANCE = 6  # bits of 64; near-identical frames of the same clip stay inside this
_MAX_ENTRIES = 2000


def perceptual_hash(path: Path, media_type: str) -> int | None:
    """64-bit dHash of the image, or of a video's frame at ~0.5 s; None when it cannot be read."""
    from PIL import Image

    try:
        if media_type == "video":
            from pipeline.sideplot_media import run_command_bytes

            raw = run_command_bytes(
                ["ffmpeg", "-v", "error", "-ss", "0.5", "-i", str(path), "-frames:v", "1",
                 "-f", "image2pipe", "-vcodec", "png", "-"], timeout=120)
            source = Image.open(io.BytesIO(raw))
        else:
            source = Image.open(path)
        with source:
            small = source.convert("L").resize((9, 8), Image.LANCZOS)
        pixels = small.tobytes()
        bits = 0
        for row in range(8):
            for col in range(8):
                bits = (bits << 1) | (pixels[row * 9 + col] > pixels[row * 9 + col + 1])
        return bits
    except Exception:
        return None


class AssetLedger:
    """Persisted record of recently used assets (atomic JSON, cooldown window)."""

    def __init__(self, path: Path, cooldown_days: float = COOLDOWN_DAYS, video_id: str = ""):
        # Entries of ``video_id`` itself never block it, so a rebuild may reuse its own media.
        self.video_id = video_id
        self._new: list[dict[str, Any]] = []
        self.path = Path(path)
        self.cooldown_seconds = cooldown_days * 86400
        self.entries: list[dict[str, Any]] = []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.entries = [e for e in data.get("entries", []) if isinstance(e, dict)]
        except (OSError, ValueError):
            pass

    def _recent(self, now: float | None = None) -> list[dict[str, Any]]:
        cutoff = (time.time() if now is None else now) - self.cooldown_seconds
        return [e for e in self.entries
                if float(e.get("ts", 0)) >= cutoff and not (self.video_id and e.get("video") == self.video_id)]

    def recent_identities(self, now: float | None = None) -> set[str]:
        return {str(e["identity"]) for e in self._recent(now) if e.get("identity")}

    def recent_hashes(self, now: float | None = None) -> set[str]:
        return {str(e["sha256"]) for e in self._recent(now) if e.get("sha256")}

    def is_similar(self, phash: int | None, now: float | None = None) -> bool:
        """True when ``phash`` is within the Hamming threshold of a recently used asset."""
        if phash is None:
            return False
        for entry in self._recent(now):
            other = entry.get("phash")
            if other is not None and bin(int(other) ^ phash).count("1") <= PHASH_MAX_DISTANCE:
                return True
        return False

    def record(self, identity: str, sha256: str, phash: int | None, now: float | None = None) -> None:
        self._new.append({"identity": identity, "sha256": sha256, "phash": phash,
                          "video": self.video_id, "ts": time.time() if now is None else now})

    def save(self) -> None:
        cutoff = time.time() - self.cooldown_seconds
        old = [e for e in self.entries if float(e.get("ts", 0)) >= cutoff
               and not (self.video_id and e.get("video") == self.video_id)]
        atomic_write_json(self.path, {"version": 1, "entries": (old + self._new)[-_MAX_ENTRIES:]})
