"""Dependency-light measurements for rendered video frames."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np
from pipeline.qa.gates import GateContext, GateResult, Status


MIN_LUMINANCE = 12.0
MAX_DUPLICATE_MEAN_DELTA = 1.0
FREEZE_MIN_SECONDS = 2.0
MAX_SAMPLE_SPACING_SECONDS = 1.0

# The procedural lane renders deliberate flat vector art on smooth gradients.
# The historical low-detail gate timed the *mean* neighbouring-pixel
# difference, which is an area-weighted photographic-detail metric: a dark
# room card with a small character on a smooth gradient measures ~2.8-3.0 even
# though it is fully valid art (measured across the finished fruit renders),
# while it approaches 0 for genuinely degenerate frames (solid fill, bare
# ramp, black). Gate the frame on *edge presence* instead: the fraction of
# pixels that carry a visible luminance step. Real renders keep >2% of pixels
# on strong edges; flat/ramp/black frames keep ~0%.
MIN_EDGE_FRACTION = 0.012
EDGE_LUMINANCE_STEP = 8.0


@dataclass(frozen=True)
class FrameQuality:
    luminance: float
    contrast: float
    detail: float
    edge_fraction: float
    near_black: bool
    low_detail: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "luminance": self.luminance,
            "contrast": self.contrast,
            "detail": self.detail,
            "edge_fraction": self.edge_fraction,
            "near_black": self.near_black,
            "low_detail": self.low_detail,
        }


@dataclass(frozen=True)
class VisualQualityReport:
    samples: tuple[tuple[float, FrameQuality], ...]
    duplicate_pairs: tuple[tuple[float, float], ...]

    @property
    def insufficient_temporal_sampling(self) -> bool:
        times = [t for t, _ in self.samples]
        return len(times) < 2 or any(not np.isfinite(a) or not np.isfinite(b) or b <= a or b - a > MAX_SAMPLE_SPACING_SECONDS for a, b in zip(times, times[1:]))

    @property
    def frozen(self) -> bool:
        start = end = None
        for left, right in self.duplicate_pairs:
            if end != left:
                start = left
            end = right
            if end - start >= FREEZE_MIN_SECONDS:
                return True
        return False

    @property
    def passed(self) -> bool:
        return not self.insufficient_temporal_sampling and not self.frozen and all(
            not sample.near_black and not sample.low_detail
            for _, sample in self.samples
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "insufficient_temporal_sampling": self.insufficient_temporal_sampling,
            "samples": [
                {"timestamp": timestamp, **quality.to_dict()}
                for timestamp, quality in self.samples
            ],
            "duplicate_pairs": [list(pair) for pair in self.duplicate_pairs],
        }


def _as_rgb(frame: np.ndarray) -> np.ndarray:
    array = np.asarray(frame)
    if array.ndim != 3 or array.shape[2] != 3:
        raise ValueError("Frame must have shape (height, width, 3)")
    if array.shape[0] < 2 or array.shape[1] < 2:
        raise ValueError("Frame must be at least 2x2 pixels")
    return np.clip(array, 0, 255).astype(np.uint8, copy=False)


def measure_frame_quality(frame: np.ndarray) -> FrameQuality:
    """Measure exposure, contrast, detail, and edge presence without opening media files."""
    rgb = _as_rgb(frame)
    gray = rgb.astype(np.float32).mean(axis=2)
    luminance = float(gray.mean())
    contrast = float(gray.std())
    vertical_detail = float(np.abs(np.diff(gray, axis=0)).mean())
    horizontal_detail = float(np.abs(np.diff(gray, axis=1)).mean())
    detail = vertical_detail + horizontal_detail
    edge_map = np.zeros(gray.shape, dtype=bool)
    edge_map[:-1, :] |= np.abs(np.diff(gray, axis=0)) >= EDGE_LUMINANCE_STEP
    edge_map[:, :-1] |= np.abs(np.diff(gray, axis=1)) >= EDGE_LUMINANCE_STEP
    edge_fraction = float(edge_map.mean())
    return FrameQuality(
        luminance=luminance,
        contrast=contrast,
        detail=detail,
        edge_fraction=edge_fraction,
        near_black=luminance < MIN_LUMINANCE,
        low_detail=edge_fraction < MIN_EDGE_FRACTION,
    )


def _signature(frame: np.ndarray) -> np.ndarray:
    rgb = _as_rgb(frame).astype(np.float32)
    height, width = rgb.shape[:2]
    y_indices = np.linspace(0, height - 1, 16, dtype=int)
    x_indices = np.linspace(0, width - 1, 16, dtype=int)
    return rgb[np.ix_(y_indices, x_indices)].mean(axis=2)


def evaluate_visual_samples(
    samples: Iterable[tuple[float, np.ndarray]],
) -> VisualQualityReport:
    """Evaluate labelled frames and identify visually duplicated samples."""
    normalized = [(float(timestamp), _as_rgb(frame)) for timestamp, frame in samples]
    measurements = tuple(
        (timestamp, measure_frame_quality(frame))
        for timestamp, frame in normalized
    )
    signatures = [(timestamp, _signature(frame)) for timestamp, frame in normalized]
    duplicates: list[tuple[float, float]] = []
    for (left_time, left_signature), (right_time, right_signature) in zip(signatures, signatures[1:]):
        delta = float(np.abs(left_signature - right_signature).mean())
        if 0 < right_time - left_time <= MAX_SAMPLE_SPACING_SECONDS and delta <= MAX_DUPLICATE_MEAN_DELTA:
            duplicates.append((left_time, right_time))
    return VisualQualityReport(
        samples=measurements,
        duplicate_pairs=tuple(duplicates),
    )


def evaluate_video_file(
    video_path: str,
    *,
    sample_count: int = 5,
) -> VisualQualityReport:
    """Sample a rendered video and apply the same dependency-light frame gates."""
    try:
        from moviepy.editor import VideoFileClip
    except ImportError:
        from moviepy import VideoFileClip

    clip = VideoFileClip(video_path)
    try:
        duration = max(0.0, float(clip.duration or 0.0))
        count = max(2, int(sample_count), int(np.ceil(max(0.0, duration - 0.05))) + 1)
        if duration <= 0.0:
            raise ValueError("video has no measurable duration")
        timestamps = np.linspace(0.0, max(0.0, duration - 0.05), count)
        samples = [(float(timestamp), clip.get_frame(float(timestamp))) for timestamp in timestamps]
        return evaluate_visual_samples(samples)
    finally:
        clip.close()


def visual_gate(ctx: GateContext) -> GateResult:
    """Evaluate the exact requested video with fail-closed evidence."""
    import hashlib
    from pathlib import Path
    from pipeline.qa.gates import GateResult, Status
    try:
        path = Path(ctx.video_path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        report = evaluate_video_file(str(path))
        evidence = {"sha256": digest, "video_path": str(path), "measurements": report.to_dict()}
        if not report.samples:
            return GateResult("visual", Status.FAIL, "no visual samples", evidence, True)
        if report.insufficient_temporal_sampling:
            return GateResult("visual", Status.ERROR, "insufficient temporal sampling", evidence, True)
        return GateResult("visual", Status.PASS if report.passed else Status.FAIL,
                          "Visual samples passed" if report.passed else "Visual samples failed or insufficient", evidence, True)
    except Exception as exc:
        return GateResult("visual", Status.ERROR, str(exc), {"exception": repr(exc)}, True)
