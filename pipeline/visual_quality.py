"""Dependency-light measurements for rendered video frames."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np


MIN_LUMINANCE = 12.0
MIN_DETAIL = 3.0
MAX_DUPLICATE_MEAN_DELTA = 1.0


@dataclass(frozen=True)
class FrameQuality:
    luminance: float
    contrast: float
    detail: float
    near_black: bool
    low_detail: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "luminance": self.luminance,
            "contrast": self.contrast,
            "detail": self.detail,
            "near_black": self.near_black,
            "low_detail": self.low_detail,
        }


@dataclass(frozen=True)
class VisualQualityReport:
    samples: tuple[tuple[float, FrameQuality], ...]
    duplicate_pairs: tuple[tuple[float, float], ...]

    @property
    def passed(self) -> bool:
        return not self.duplicate_pairs and all(
            not sample.near_black and not sample.low_detail
            for _, sample in self.samples
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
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
    """Measure exposure, contrast, and detail without opening media files."""
    rgb = _as_rgb(frame)
    gray = rgb.astype(np.float32).mean(axis=2)
    luminance = float(gray.mean())
    contrast = float(gray.std())
    vertical_detail = float(np.abs(np.diff(gray, axis=0)).mean())
    horizontal_detail = float(np.abs(np.diff(gray, axis=1)).mean())
    detail = vertical_detail + horizontal_detail
    return FrameQuality(
        luminance=luminance,
        contrast=contrast,
        detail=detail,
        near_black=luminance < MIN_LUMINANCE,
        low_detail=detail < MIN_DETAIL,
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
    for index, (left_time, left_signature) in enumerate(signatures):
        for right_time, right_signature in signatures[index + 1 :]:
            delta = float(np.abs(left_signature - right_signature).mean())
            if delta <= MAX_DUPLICATE_MEAN_DELTA:
                duplicates.append((left_time, right_time))
    return VisualQualityReport(
        samples=measurements,
        duplicate_pairs=tuple(duplicates),
    )
