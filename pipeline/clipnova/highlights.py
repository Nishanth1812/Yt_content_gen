"""ClipNova highlight detection — auto audio-energy based viral moment picking.

Extracts game moments from long clips by analyzing audio energy (RMS over
short-time windows). Output is a list of HighlightWindow objects with
start/end times for each viral segment.
"""

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

from pipeline.artifacts import atomic_write_json

_FPS = 16000


@dataclass(frozen=True)
class HighlightWindow:
    """A detected viral moment with start/end times in seconds."""

    clip_id: str
    start: float
    end: float
    energy_score: float
    type: str = "highlight"

    @property
    def duration(self) -> float:
        return self.end - self.start


def _windowed_energy(samples: np.ndarray, window_seconds: float) -> np.ndarray:
    """Return RMS energy per non-overlapping window of ``samples``.

    ``samples`` is a 1-D float array in [-1, 1].
    """
    window = max(1, int(_FPS * window_seconds))
    usable = (len(samples) // window) * window
    reshaped = samples[:usable].reshape(-1, window)
    return np.sqrt(np.mean(reshaped**2, axis=1))


def _detect_peaks(
    energy: np.ndarray,
    window_seconds: float,
    energy_threshold: float | None,
    min_gap_seconds: float,
) -> list[int]:
    """Return sample indices of energy peaks above the adaptive threshold."""
    if energy.size == 0:
        return []
    if energy_threshold is None:
        energy_threshold = float(np.mean(energy) + 1.5 * np.std(energy))
    gap = max(1, int(min_gap_seconds / window_seconds))

    peaks: list[int] = []
    for index, value in enumerate(energy):
        if value < energy_threshold:
            continue
        if peaks and index - peaks[-1] < gap:
            # Keep the stronger of two nearby peaks.
            if energy[index] > energy[peaks[-1]]:
                peaks[-1] = index
            continue
        peaks.append(index)
    return peaks


def _expand_window(
    energy: np.ndarray,
    peak_index: int,
    window_seconds: float,
    min_duration: float,
    max_duration: float,
) -> tuple[float, float]:
    """Grow a window around a peak until energy drops to 70% of peak."""
    if energy.size == 0:
        return 0.0, 0.0
    peak_energy = energy[peak_index]
    floor = max(peak_energy * 0.7, np.mean(energy))
    max_steps = int(max_duration / window_seconds)
    start_idx = peak_index
    while start_idx > 0 and peak_index - start_idx < max_steps:
        if energy[start_idx - 1] <= floor:
            break
        start_idx -= 1
    end_idx = peak_index
    while end_idx < energy.size - 1 and end_idx - peak_index < max_steps:
        if energy[end_idx + 1] <= floor:
            break
        end_idx += 1

    start = max(0.0, start_idx * window_seconds)
    end = min(energy.size * window_seconds, (end_idx + 1) * window_seconds)
    if end - start < min_duration:
        # Pad symmetrically to the minimum requested duration.
        missing = min_duration - (end - start)
        start = max(0.0, start - missing / 2)
        end = min(start + min_duration, energy.size * window_seconds)
        start = max(0.0, end - min_duration)
    return start, end


def _read_audio_mono(audio_path: Path, sample_rate: int = _FPS) -> np.ndarray:
    """Decode audio to a mono float array in [-1, 1] using ffmpeg."""
    import shutil
    import subprocess

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found on PATH")
    result = subprocess.run(
        [
            ffmpeg,
            "-nostdin",
            "-loglevel",
            "error",
            "-i",
            str(audio_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(sample_rate),
            "-f",
            "f32le",
            "-",
        ],
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg decode failed: {message}")
    return np.frombuffer(result.stdout, dtype=np.float32).copy()


def detect_highlights_from_audio(
    audio_path: Path,
    clip_id: str,
    min_duration: float = 15.0,
    max_duration: float = 30.0,
    min_gap_seconds: float = 5.0,
    energy_threshold: float | None = None,
    max_highlights: int = 1,
) -> list[HighlightWindow]:
    """Detect viral moments from a clip's audio by energy contour.

    Args:
        audio_path: Path to the audio file (usually the staged clip).
        clip_id: Identifier for the clip being analyzed.
        min_duration: Minimum highlight duration in seconds.
        max_duration: Maximum highlight duration in seconds.
        min_gap_seconds: Minimum gap between distinct highlights.
        energy_threshold: Optional fixed threshold; defaults to mean + 1.5*std.
        max_highlights: Maximum number of highlights to return (ranked).

    Returns:
        Highlights sorted by energy score, highest first.
    """
    if not audio_path.exists():
        return []

    window_seconds = 0.25
    try:
        mono = _read_audio_mono(audio_path, sample_rate=_FPS)
    except Exception as exc:
        print(f"      Warning: Highlight detection failed for {audio_path}: {exc}")
        return []

    energy = _windowed_energy(mono, window_seconds)
    peaks = _detect_peaks(energy, window_seconds, energy_threshold, min_gap_seconds)

    windows: list[HighlightWindow] = []
    for peak in peaks:
        start, end = _expand_window(
            energy, peak, window_seconds, min_duration, max_duration
        )
        if end - start <= 0:
            continue
        window_energy = energy[
            int(start / window_seconds): int(end / window_seconds)
        ]
        spread = float(np.std(window_energy)) / (float(np.mean(window_energy)) + 1e-6)
        score = float(energy[peak] * (1.0 + spread))
        windows.append(
            HighlightWindow(
                clip_id=clip_id,
                start=round(start, 2),
                end=round(end, 2),
                energy_score=round(score, 4),
            )
        )

    windows.sort(key=lambda item: item.energy_score, reverse=True)
    return windows[:max_highlights]


def save_highlight_windows(highlights: list[HighlightWindow], output_path: Path) -> None:
    """Save highlight windows to a JSON file atomically."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "highlights": [
            {
                "clip_id": item.clip_id,
                "start": item.start,
                "end": item.end,
                "duration": item.duration,
                "energy_score": item.energy_score,
                "type": item.type,
            }
            for item in highlights
        ],
    }
    atomic_write_json(output_path, payload)


def load_highlight_windows(input_path: Path) -> list[HighlightWindow]:
    """Load highlight windows from a JSON file."""
    if not input_path.exists():
        return []
    data = json.loads(input_path.read_text(encoding="utf-8"))
    return [
        HighlightWindow(
            clip_id=item["clip_id"],
            start=item["start"],
            end=item["end"],
            energy_score=item["energy_score"],
            type=item.get("type", "highlight"),
        )
        for item in data.get("highlights", [])
    ]
