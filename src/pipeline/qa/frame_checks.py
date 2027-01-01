"""Rendered-frame QA: measures the delivered pixels, not the plan.

Three checks, all from real frames decoded with ffmpeg (numpy + PIL only):

* ``text_box`` / ``overlay_hits`` - where caption/cover text actually landed
  versus the Shorts UI overlay zones (top bar, right action rail, bottom
  channel/description block).
* ``visual_change_in_window`` - at least one visible change in the first 3 s.
* ``pacing_report`` - shot-length variance from detected hard cuts; flags
  monotone pacing.

shortcut: text is found as near-white or Roblox keyword-yellow (#ffd93d) pixels
hugging near-black pixels (the caption/cover outline style); other text colours
are not detected, and bright footage with dark edges can false-positive.
Callers treat overlap as a warning. ``text_box`` can crop to a caption band so
top town-rule text and a lower Follow-for-more line are not treated as spoken
captions; the default still scans the whole frame.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Sequence

import numpy as np

SAMPLE_FPS = 4
SAMPLE_SIZE = (108, 192)  # w, h of the grayscale analysis frames
CHANGE_MEAN = 1.0  # mean abs luma delta (0-255) that counts as a visible change
CHANGE_PIXEL = 12  # a pixel "changed" when its luma moved at least this much
CHANGE_FRACTION = 0.01  # ...and this share of the frame changed (catches small moving regions)
CUT_THRESHOLD = 14.0  # consecutive-frame delta that counts as a hard cut
FIRST_WINDOW_SECONDS = 3.0
MONOTONE_CV = 0.2
MIN_SHOTS_FOR_VARIANCE = 4
LONG_SINGLE_SHOT_SECONDS = 8.0
TEXT_BOX_FRAME_SIZE = (270, 480)
MIN_TEXT_PIXELS = 40
OVERLAP_MIN_FRACTION = 0.02
#: Roblox keyword highlight used on spoken captions.
ROBLOX_KEYWORD_YELLOW = (255, 217, 61)  # #ffd93d
YELLOW_CHANNEL_TOLERANCE = (28, 32, 36)
#: Default spoken-caption band as fractions of frame height. Top town-rule
#: text and the lower Follow-for-more line sit outside this window.
DEFAULT_CAPTION_BAND = (0.28, 0.78)


def overlay_zones(width: int, height: int) -> dict[str, tuple[float, float, float, float]]:
    """Shorts UI overlay zones as (x0, y0, x1, y1) pixel boxes for a frame of this size."""
    return {
        "top_bar": (0.0, 0.0, float(width), 0.07 * height),
        "right_rail": (0.84 * width, 0.45 * height, float(width), 0.90 * height),
        "bottom_meta": (0.0, 0.80 * height, float(width), float(height)),
    }


def overlay_hits(
    box: Sequence[float], width: int, height: int, min_fraction: float = OVERLAP_MIN_FRACTION
) -> list[str]:
    """Names of overlay zones covering at least ``min_fraction`` of ``box`` (x0, y0, x1, y1)."""
    x0, y0, x1, y1 = box
    area = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    if area <= 0:
        return []
    hits = []
    for name, (zx0, zy0, zx1, zy1) in overlay_zones(width, height).items():
        inter = max(0.0, min(x1, zx1) - max(x0, zx0)) * max(0.0, min(y1, zy1) - max(y0, zy0))
        if inter / area >= min_fraction:
            hits.append(name)
    return hits


def _dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    padded = np.pad(mask, radius)
    out = np.zeros_like(mask)
    h, w = mask.shape
    for dy in range(2 * radius + 1):
        for dx in range(2 * radius + 1):
            out |= padded[dy:dy + h, dx:dx + w]
    return out


def _keyword_yellow_mask(rgb: np.ndarray) -> np.ndarray:
    """True where a pixel is close to the Roblox caption keyword yellow."""
    target = np.array(ROBLOX_KEYWORD_YELLOW, dtype=np.int16)
    delta = np.abs(rgb.astype(np.int16) - target)
    tol = np.array(YELLOW_CHANNEL_TOLERANCE, dtype=np.int16)
    return np.all(delta <= tol, axis=2)


def text_box(
    rgb: np.ndarray,
    *,
    caption_band: tuple[float, float] | None = None,
) -> tuple[float, float, float, float] | None:
    """Bounding box (x0, y0, x1, y1) of outlined caption text, or None.

    Detects near-white glyphs and the Roblox keyword yellow ``#ffd93d``.
    ``caption_band`` is an optional ``(y0, y1)`` pair of frame-height fractions;
    pixels outside that band are ignored so top town-rule text and a lower
    Follow-for-more line are not treated as spoken captions. ``None`` keeps the
    previous full-frame scan so existing callers stay unchanged.
    """
    height = rgb.shape[0]
    y_off = 0
    region = rgb
    if caption_band is not None:
        y0_frac, y1_frac = caption_band
        top = max(0, min(height, int(round(float(y0_frac) * height))))
        bottom = max(top + 1, min(height, int(round(float(y1_frac) * height))))
        region = rgb[top:bottom]
        y_off = top
    white = region.min(axis=2) >= 235
    yellow = _keyword_yellow_mask(region)
    dark = region.max(axis=2) <= 60
    ys, xs = np.nonzero((white | yellow) & _dilate(dark, 2))
    if xs.size < MIN_TEXT_PIXELS:
        return None
    x0, x1 = np.percentile(xs, [1, 99])
    y0, y1 = np.percentile(ys, [1, 99])
    return float(x0), float(y0) + y_off, float(x1) + 1, float(y1) + 1 + y_off


def _ffmpeg() -> str:
    from pipeline.qa.production_qa import resolve_ffmpeg_binary

    return resolve_ffmpeg_binary()


def _decode(args: list[str], timeout: float = 180.0) -> bytes:
    done = subprocess.run([_ffmpeg(), "-v", "error", *args], capture_output=True, timeout=timeout)
    if done.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {done.stderr.decode('utf-8', 'replace').strip()[-300:]}")
    return done.stdout


def read_gray_frames(video: str | Path, fps: int = SAMPLE_FPS, size: tuple[int, int] = SAMPLE_SIZE) -> np.ndarray:
    """All frames at ``fps`` as a (N, H, W) uint8 grayscale array (read-only on the video)."""
    w, h = size
    raw = _decode(["-i", str(video), "-vf", f"fps={fps},scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "gray", "-"])
    count = len(raw) // (w * h)
    return np.frombuffer(raw[: count * w * h], dtype=np.uint8).reshape(count, h, w)


def read_rgb_frame(video: str | Path, at: float, size: tuple[int, int] = TEXT_BOX_FRAME_SIZE) -> np.ndarray:
    w, h = size
    raw = _decode(["-ss", f"{max(at, 0.0):.3f}", "-i", str(video), "-frames:v", "1",
                   "-vf", f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
    if len(raw) < w * h * 3:
        raise RuntimeError(f"no frame decoded at {at:.2f}s")
    return np.frombuffer(raw[: w * h * 3], dtype=np.uint8).reshape(h, w, 3)


def visual_change_in_window(frames: np.ndarray, fps: int = SAMPLE_FPS, window: float = FIRST_WINDOW_SECONDS) -> dict:
    """Largest mean luma change from frame 0 within the first ``window`` seconds."""
    n = min(len(frames), int(window * fps) + 1)
    if n < 2:
        return {"measured": False, "max_delta": None, "changed": False}
    base = frames[0].astype(np.int16)
    mean_top, frac_top = 0.0, 0.0
    for i in range(1, n):
        diff = np.abs(frames[i].astype(np.int16) - base)
        mean_top = max(mean_top, float(diff.mean()))
        frac_top = max(frac_top, float((diff >= CHANGE_PIXEL).mean()))
    return {"measured": True, "max_delta": round(mean_top, 2), "changed_fraction": round(frac_top, 4),
            "changed": mean_top >= CHANGE_MEAN or frac_top >= CHANGE_FRACTION}


def shot_durations(frames: np.ndarray, fps: int = SAMPLE_FPS) -> list[float]:
    """Shot lengths in seconds, split at hard cuts between consecutive sampled frames."""
    if len(frames) < 2:
        return [len(frames) / fps] if len(frames) else []
    f = frames.astype(np.int16)
    deltas = np.abs(f[1:] - f[:-1]).mean(axis=(1, 2))
    cuts = [i + 1 for i, d in enumerate(deltas) if d >= CUT_THRESHOLD]
    edges = [0, *cuts, len(frames)]
    return [(b - a) / fps for a, b in zip(edges, edges[1:])]


def pacing_report(durations: Sequence[float]) -> dict:
    """Shot-length stats; ``monotone`` when lengths barely vary or one shot fills the video."""
    n = len(durations)
    if not n:
        return {"measured": False, "shots": 0, "monotone": False}
    mean = float(np.mean(durations))
    cv = float(np.std(durations) / mean) if mean > 0 else 0.0
    monotone = (n >= MIN_SHOTS_FOR_VARIANCE and cv < MONOTONE_CV) or (n == 1 and durations[0] > LONG_SINGLE_SHOT_SECONDS)
    return {"measured": True, "shots": n, "mean_seconds": round(mean, 2), "cv": round(cv, 3), "monotone": monotone}


def caption_boxes(
    video: str | Path,
    times: Sequence[float],
    size: tuple[int, int] = TEXT_BOX_FRAME_SIZE,
    caption_band: tuple[float, float] | None = None,
) -> list[dict]:
    """Detected text box per sample time, scaled to the sampled frame; each entry has its overlay hits.

    ``caption_band`` is passed through to ``text_box`` so a caller can ignore
    town-rule text and a Follow-for-more line. ``None`` keeps the full-frame scan.
    """
    w, h = size
    out = []
    for at in times:
        box = text_box(read_rgb_frame(video, at, size), caption_band=caption_band)
        out.append({"at": round(float(at), 2), "box": box, "hits": overlay_hits(box, w, h) if box else []})
    return out


def cover_box(path: str | Path) -> dict:
    """Same text-box check on a cover image."""
    from PIL import Image

    with Image.open(path) as image:
        rgb = np.asarray(image.convert("RGB"))
    box = text_box(rgb)
    h, w = rgb.shape[:2]
    return {"box": box, "hits": overlay_hits(box, w, h) if box else [], "size": [w, h]}


def sample_times(spans: Sequence[tuple[float, float]], limit: int = 5) -> list[float]:
    """Up to ``limit`` span midpoints spread evenly across the spans."""
    mids = [(a + b) / 2 for a, b in spans if b > a]
    if len(mids) <= limit:
        return mids
    step = (len(mids) - 1) / (limit - 1)
    return [mids[round(i * step)] for i in range(limit)]
