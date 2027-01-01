"""Production-quality gate for the DELIVERED video.

One module that measures the rendered artifact once the render is finished
and fails the build with a named reason when a gate breaks. It replaces the
scattered parts of the old QA lane (`src/pipeline/content_qa.py` returns
hard-coded "passed" strings for most checks and `src/pipeline/visual_quality.py`
is never called) and adds the gates that never existed: integrated loudness,
true peak, audio/video sync, black and frozen frames, caption safety and
content policy.

Design rules:

* Every gate is always evaluated and every result is collected, so one
  failure never hides the rest of the report.
* A gate whose *input* is not available (no alignment was produced, no
  drift report exists, ...) is reported explicitly as ``measured="not
  measured"`` with warning severity and a detail naming what the caller
  must supply. A required artifact (the delivered video) that cannot be
  probed at all fails hard instead.
* Nothing is ever reported as passing with a fabricated number. An
  unmeasured gate therefore has ``passed=False`` too: an absent input is
  neither a measured pass nor a measured failure, and must never be counted
  as a pass. Advisory (warning-severity) gates still do not block the build,
  so legacy reports that lack the newer inputs remain schedulable.
* Every result carries a machine-readable ``status`` (``"pass"``,
  ``"fail"`` or ``"not_measured"``) so callers can tell those three states
  apart without string-matching ``measured``.

The speaker-alignment / drift / loudness inputs are the plain ``to_dict()``
shapes of the Phase 1 dataclasses (:class:`pipeline.audio.aligner
.WordAlignment`, ``DriftReport``, :class:`pipeline.audio.mixdown
.LoudnessMeasurement`), so this module stays decoupled from those
implementations.
"""

from __future__ import annotations

import functools
import json
import math
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence
from pipeline.qa.gates import GateContext, GateResult as P1GateResult, HARD_BLOCKERS, hard_gates_enabled

__all__ = [
    "BANNED_PHRASES",
    "BLACK_PIX_TH",
    "BLACK_TAIL_END_SLACK_SECONDS",
    "BLACK_TAIL_MIN_DURATION",
    "CAPTION_MAX_ON_SCREEN_SECONDS",
    "CAPTION_SAFE_BAND_MAX_Y",
    "CAPTION_SAFE_RIGHT_EDGE_X",
    "CAPTION_TEXT_CHARS_PER_SECOND",
    "CAPTION_WRAP_CHAR_BUDGET",
    "DEFAULT_DRIFT_THRESHOLD",
    "DEFAULT_TARGET_LUFS",
    "DEFAULT_TRUE_PEAK_DB",
    "GATE_NAMES",
    "HOOK_DELIVERY_LIMIT_SECONDS",
    "TEXT_SHARE_CEILING",
    "NOT_MEASURED",
    "GateResult",
    "QaContext",
    "QaReport",
    "detect_black_intervals",
    "detect_freeze_starts",
    "measure_head_silence",
    "measure_loudness",
    "probe_media",
    "resolve_ffmpeg_binary",
    "resolve_ffprobe_binary",
    "run_production_qa",
]

# ---------------------------------------------------------------------------
# Configurable thresholds (defaults; the context can override most of them)
# ---------------------------------------------------------------------------

DEFAULT_TARGET_LUFS = -14.0
DEFAULT_TRUE_PEAK_DB = -1.0
Loudness_tolerans = 0.5  # LU
TRUE_PEAK_TOLERANCE = 0.2  # dB
DEFAULT_DRIFT_THRESHOLD = 0.8
HEAD_SILENCE_BUDGET_SECONDS = 0.12
HOOK_DELIVERY_LIMIT_SECONDS = 3.0
#: How close to the end of the video a black interval must reach to count as a
#: dead final sample. ffmpeg reports black_end at the first non-black frame (or
#: at EOF), so a few frames of slack absorb frame-timing rounding without
#: mistaking an ordinary mid-video black stretch for the ending.
BLACK_TAIL_END_SLACK_SECONDS = 0.15

#: Conservative blackdetect pixel threshold. The old 0.10 (luma ~26/255) also
#: called a legitimately dark final scene "black"; 0.08 (~20/255) still catches
#: true black (including compressed limited-range black) while preserving dark
#: non-black footage. This is a pixel heuristic, not proof of a dead sample.
BLACK_PIX_TH = 0.08
#: A dead final sample can be shorter than the 0.4s the general black_frames
#: gate needs. The tail gate looks for a shorter stretch but only accepts one
#: that actually reaches the last video frame, so mid-edit dips still pass.
BLACK_TAIL_MIN_DURATION = 0.12

#: The spoken hook may not eat more than this share of the video.
HOOK_MAX_VIDEO_SHARE = 0.15
CAPTION_MAX_ON_SCREEN_SECONDS = 4.0
CAPTION_WRAP_CHAR_BUDGET = 28
CAPTION_MAX_LINES = 2
CAPTION_TEXT_CHARS_PER_SECOND = 17.0
CAPTION_SAFE_BAND_MAX_Y = 1250
CAPTION_SAFE_RIGHT_EDGE_X = 900

#: How close to the start of the file a silent region has to begin to count
#: as leading silence.
HEAD_SILENCE_SEARCH_SECONDS = 0.25
MAX_STATIC_SHOT_SLACK_SECONDS = 2.0  # moving shots may overrun by this much
SHOT_COVER_GAP_SECONDS = 0.2
STREAM_START_SLACK_SECONDS = 0.05
Loudness_fallback = -70.0  # reported for silence / "-inf" measurements

#: The single literal that marks a gate whose input was unavailable. Kept as a
#: constant so ``GateResult.status`` and every producer agree on the sentinel.
NOT_MEASURED = "not measured"

#: Phrases a narration may never contain (filler, platform bait, series-yap).
BANNED_PHRASES: tuple[str, ...] = (
    "in this video",
    "let me explain",
    "subscribe",
    "follow me",
    "like and share",
    "part 1",
    "link in bio",
    "type yes",
    "comment yes",
)

_FFMPEG_KNOWN_DIR = Path(
    os.environ.get("LOCALAPPDATA", "") + r"\Microsoft\WinGet\Packages"
    r"\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
    r"\ffmpeg-7.1.1-full_build\bin"
)

# ---------------------------------------------------------------------------
# Gate / report data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GateResult:
    """Outcome of a single named production gate."""

    name: str
    passed: bool
    measured: str  # the measured value as a human-readable string
    expected: str  # the allowed range / requirement
    detail: str = ""  # extra context
    severity: str = "error"  # "error" | "warning"

    @property
    def status(self) -> str:
        """Machine-readable outcome: ``"pass"``, ``"fail"`` or ``"not_measured"``.

        Derived from the existing fields so every gate return site stays
        unchanged and old callers keep working. An unavailable input is never
        conflated with a measured fail even though both have ``passed=False``.
        """
        if self.measured == NOT_MEASURED:
            return "not_measured"
        return "pass" if self.passed else "fail"

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "passed": self.passed,
            "measured": self.measured,
            "expected": self.expected,
            "detail": self.detail,
            "severity": self.severity,
            "status": self.status,
        }


@dataclass(frozen=True)
class QaContext:
    """Everything the gates need, assembled by the caller from real artifacts."""

    video_path: str = ""
    audio_path: str = ""
    shot_plan: dict | None = None  # ShotPlan.to_dict()
    captions: Sequence = ()  # (text, start, end) tuples or {"text","start","end"} dicts
    alignment: dict | None = None  # WordAlignment.to_dict()
    loudness: dict | None = None  # LoudnessMeasurement.to_dict()
    drift: dict | None = None  # DriftReport.to_dict()
    script: str = ""
    on_screen_hook: str = ""
    hook_audio_end: float = 0.0  # when the hook line finishes being spoken
    target_duration: float = 36.0
    target_loudness: float = DEFAULT_TARGET_LUFS
    target_true_peak: float = DEFAULT_TRUE_PEAK_DB
    max_static_shot_seconds: float = 4.0
    min_duration: float = 15.0
    max_duration: float = 60.0
    frame_rate: int = 30
    width: int = 1080
    height: int = 1920
    content_id_claim: bool = False  # an active Content ID claim, if known
    caption_style: dict | None = None  # design tokens: block centre / max height
    asset_licenses: Sequence = ()  # one licence string (or {"license": ...} dict) per asset used
    cover_path: str = ""  # delivered cover image, checked against the Shorts UI overlay


@dataclass(frozen=True)
class QaReport:
    """The complete gate-by-gate result of one production QA run."""

    passed: bool
    gates: tuple[GateResult, ...]

    def failures(self) -> tuple[GateResult, ...]:
        """Every ERROR-severity gate that did not pass."""
        return tuple(g for g in self.gates if g.severity == "error" and not g.passed)

    def warnings(self) -> tuple[GateResult, ...]:
        """Every WARNING-severity gate that did not pass."""
        return tuple(g for g in self.gates if g.severity == "warning" and not g.passed)

    def not_measured(self) -> tuple[GateResult, ...]:
        """Every gate whose input was unavailable (never counted as a pass)."""
        return tuple(g for g in self.gates if g.status == "not_measured")

    def summary(self) -> dict[str, int]:
        """Counts that keep measured outcomes distinct from unavailable inputs."""
        return {
            "gates": len(self.gates),
            "passed": sum(g.status == "pass" for g in self.gates),
            "failed": sum(g.status == "fail" for g in self.gates),
            "not_measured": len(self.not_measured()),
            "warnings": len(self.warnings()),
        }

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "summary": self.summary(),
            "gates": [gate.to_dict() for gate in self.gates],
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent)


# ---------------------------------------------------------------------------
# ffmpeg / ffprobe binary resolution and subprocess plumbing
# ---------------------------------------------------------------------------


def _resolve_binary(env_var: str, name: str) -> str:
    """Resolve an ffmpeg-family binary: env var, PATH, then the known install."""
    override = os.environ.get(env_var, "").strip()
    if override:
        if Path(override).is_file():
            return override
        raise RuntimeError(f"{env_var} is set to {override!r} but the file does not exist")

    on_path = shutil.which(name)
    if on_path:
        return on_path

    candidate = _FFMPEG_KNOWN_DIR / f"{name}.exe"
    if candidate.is_file():
        return str(candidate)
    raise RuntimeError(f"Could not locate '{name}': set {env_var}")


def resolve_ffmpeg_binary() -> str:
    """Path to ffmpeg (env ``FFMPEG_BINARY``, ``shutil.which``, known install)."""
    return _resolve_binary("FFMPEG_BINARY", "ffmpeg")


def resolve_ffprobe_binary() -> str:
    """Path to ffprobe (env ``FFPROBE_BINARY``, ``shutil.which``, known install)."""
    return _resolve_binary("FFPROBE_BINARY", "ffprobe")


def _run_process(args: list[str], timeout: float = 180.0) -> tuple[int, str, str]:
    """Run a subprocess with an argument list and captured output."""
    completed = subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return completed.returncode, completed.stdout, completed.stderr


def probe_media(path: str | Path) -> dict:
    """Full ffprobe JSON (``streams`` + ``format``) for one media file."""
    ffprobe = resolve_ffprobe_binary()
    code, stdout, stderr = _run_process(
        [ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]
    )
    if code != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {stderr.strip()[-400:]}")
    parsed = json.loads(stdout)
    if not isinstance(parsed, dict) or "streams" not in parsed:
        raise RuntimeError(f"ffprobe returned an unusable probe for {path}")
    return parsed


def _probe_duration(path: str | Path) -> float:
    """Duration of one media file in seconds, or 0.0 when it cannot be read."""
    try:
        payload = probe_media(path)
    except (RuntimeError, OSError, ValueError):
        return 0.0
    best = 0.0
    for stream in payload.get("streams", []) or []:
        if not isinstance(stream, dict):
            continue
        value = _number_or(stream.get("duration"), 0.0)
        best = max(best, value)
    if best <= 0.0:
        best = _number_or((payload.get("format") or {}).get("duration"), 0.0)
    return best


# ---------------------------------------------------------------------------
# ffmpeg measurement helpers (shared with tests and the pipeline lane)
# ---------------------------------------------------------------------------

_LOUDNORM_JSON_RE = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}")
_BLACK_INTERVAL_RE = re.compile(
    r"black_start:(-?\d+(?:\.\d+)?)\s+black_end:(-?\d+(?:\.\d+)?)"
    r"\s+black_duration:(-?\d+(?:\.\d+)?)"
)
_FREEZE_START_RE = re.compile(r"freeze_start:\s*(-?\d+(?:\.\d+)?)")
_SILENCE_START_RE = re.compile(r"silence_start:\s*(-?\d+(?:\.\d+)?)")


def measure_loudness(path: str | Path) -> dict:
    """EBU R128 readout for one file via ``loudnorm=print_format=json``.

    Returns ``{"integrated_lufs", "true_peak_db", "loudness_range"}`` using
    the same field names as ``LoudnessMeasurement.to_dict()``.
    """
    ffmpeg = resolve_ffmpeg_binary()
    code, _stdout, stderr = _run_process(
        [
            ffmpeg,
            "-hide_banner",
            "-nostats",
            "-i",
            str(path),
            "-af",
            "loudnorm=print_format=json",
            "-f",
            "null",
            "-",
        ]
    )
    if code != 0:
        raise RuntimeError(f"loudnorm measurement failed for {path}: {stderr.strip()[-300:]}")

    match = _LOUDNORM_JSON_RE.search(stderr)
    if not match:
        raise RuntimeError(f"loudnorm produced no measurement JSON for {path}")
    values = json.loads(match.group(0))
    return {
        "integrated_lufs": _number_or(values.get("input_i"), Loudness_fallback),
        "true_peak_db": _number_or(values.get("input_tp"), Loudness_fallback),
        "loudness_range": _number_or(values.get("input_lra"), 0.0),
    }


def detect_black_intervals(
    path: str | Path,
    min_duration: float = 0.4,
    pix_th: float = BLACK_PIX_TH,
) -> list[tuple[float, float]]:
    """``[(start, end), ...]`` black intervals of at least ``min_duration``.

    ``min_duration`` is passed to ffmpeg as ``d``: the general gate asks for
    0.4s, the final-sample gate asks for a shorter window so a brief dead tail
    is not skipped. ``pix_th`` stays conservative so dark footage is preserved.
    """
    ffmpeg = resolve_ffmpeg_binary()
    code, _stdout, stderr = _run_process(
        [
            ffmpeg,
            "-hide_banner",
            "-nostats",
            "-i",
            str(path),
            "-vf",
            f"blackdetect=d={min_duration:g}:pix_th={pix_th:g}",
            "-f",
            "null",
            "-",
        ]
    )
    if code != 0:
        raise RuntimeError(f"blackdetect failed for {path}: {stderr.strip()[-300:]}")
    return [
        (float(start), float(end))
        for start, end, duration in _BLACK_INTERVAL_RE.findall(stderr)
        if float(duration) >= min_duration - 1e-6
    ]


def detect_freeze_starts(path: str | Path) -> list[float]:
    """Start times (seconds) of frozen intervals of at least 1.0 s.

    ``freezedetect`` only emits ``freeze_start`` after the freeze has been
    confirmed, so every reported start is by construction a freeze of at
    least ``d`` seconds.
    """
    ffmpeg = resolve_ffmpeg_binary()
    code, _stdout, stderr = _run_process(
        [
            ffmpeg,
            "-hide_banner",
            "-nostats",
            "-i",
            str(path),
            "-vf",
            "freezedetect=n=-50dB:d=1.0",
            "-f",
            "null",
            "-",
        ]
    )
    if code != 0:
        raise RuntimeError(f"freezedetect failed for {path}: {stderr.strip()[-300:]}")
    return [float(start) for start in _FREEZE_START_RE.findall(stderr)]


def measure_head_silence(path: str | Path) -> float:
    """Seconds of silence before the first speech, via ``silencedetect``.

    The audio is probed with ``silencedetect=n=-45dB:d=0.05``. The leading
    silence is the silent region that begins at the very start of the file,
    so only a ``silence_start`` at (or very near) zero counts: a mixed master
    with a music bed has no silence at the head, and its first silent region
    is the tail after the music fades out, which says nothing about the head.
    No reported silence means the audio starts loud enough, i.e. 0.0 s. Not
    meaningful for files without an audio stream, so the call decision on
    that belongs to the gate.
    """
    ffmpeg = resolve_ffmpeg_binary()
    code, _stdout, stderr = _run_process(
        [
            ffmpeg,
            "-hide_banner",
            "-nostats",
            "-vn",
            "-i",
            str(path),
            "-af",
            "silencedetect=n=-45dB:d=0.05",
            "-f",
            "null",
            "-",
        ]
    )
    if code != 0:
        raise RuntimeError(f"silencedetect failed for {path}: {stderr.strip()[-300:]}")
    starts = [float(start) for start in _SILENCE_START_RE.findall(stderr)]
    if not starts:
        return 0.0
    earliest = min(starts)
    return earliest if earliest <= HEAD_SILENCE_SEARCH_SECONDS else 0.0


def _number_or(value: Any, fallback: float) -> float:
    try:
        if value is None:
            return fallback
        if isinstance(value, str):
            value = value.strip().strip('"')
            if value.lower().startswith("-inf"):
                return Loudness_fallback
        return float(value)
    except (TypeError, ValueError):
        return fallback


# ---------------------------------------------------------------------------
# Caption / alignment / shot-plan parsing helpers
# ---------------------------------------------------------------------------


def _normalized_caption(entry: Any) -> tuple[str, float, float]:
    """Accept ``(text, start, end)`` or a ``{"text","start","end"}`` dict."""
    if isinstance(entry, dict):
        return str(entry.get("text", "")), float(entry["start"]), float(entry["end"])
    if isinstance(entry, Sequence):
        if len(entry) < 3:
            raise ValueError("caption must contain text, start and end")
        return str(entry[0]), float(entry[1]), float(entry[2])
    raise ValueError(f"unusable caption entry: {entry!r}")


def _word_tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def _alignment_words(alignment: dict) -> list[tuple[float, float, str]]:
    """``[(start, end, word), ...]`` from a ``WordAlignment.to_dict()`` shape."""
    words = alignment.get("words") or []
    parsed: list[tuple[float, float, str]] = []
    for entry in words:
        if isinstance(entry, dict):
            text = str(entry.get("word", entry.get("text", "")))
            start_raw = entry.get("start")
            end_raw = entry.get("end")
            if start_raw is None or end_raw is None:
                parsed.append((math.nan, math.nan, text))
            else:
                parsed.append((float(start_raw), float(end_raw), text))
        else:
            parsed.append((math.nan, math.nan, str(entry)))
    return parsed


def _shot_entries(shot_plan: dict) -> list[dict]:
    """Shot dicts from a ``ShotPlan.to_dict()`` shape."""
    if not isinstance(shot_plan, dict):
        return []
    shots = shot_plan.get("shots")
    if shots is None:
        shots = shot_plan.get("beats") or shot_plan.get("segments") or []
    return [shot for shot in shots if isinstance(shot, dict)]


def _shot_field(shot: dict, *names: str) -> float | None:
    for name in names:
        if name in shot:
            try:
                return float(shot[name])
            except (TypeError, ValueError):
                continue
    return None


def _shot_motion(shot: dict) -> str:
    motion = shot.get("motion", shot.get("movement", "static"))
    return str(motion or "static").strip().lower()


def _wrapped_line_count(text: str, budget: int = CAPTION_WRAP_CHAR_BUDGET) -> int:
    """Greedy word-wrap line count under a fixed characters-per-line budget."""
    lines, current = 1, 0
    for word in text.split():
        width = len(word) + (1 if current else 0)
        if current and current + width > budget:
            lines += 1
            current = len(word)
        else:
            current += width
    return lines


# ---------------------------------------------------------------------------
# Internal per-run state
# ---------------------------------------------------------------------------


class _QaInputs:
    """Probe-derived view over one context, computed once per QA run."""

    def __init__(self, context: QaContext, probe: dict | None = None) -> None:
        self.context = context
        self.video_path = str(context.video_path or "").strip()
        self.probe = probe
        self.probe_error = ""
        if self.probe is None and self.video_path:
            try:
                self.probe = probe_media(self.video_path)
            except Exception as error:  # noqa: BLE001 - reported per gate
                self.probe_error = f"{error}"
        self._video_duration: float | None = None
        self._audio_duration: float | None = None
        self._fps: float | None = None
        self._loudness = context.loudness if context.loudness else None
        self._loudness_source = "supplied by the caller" if self._loudness else ""
        self._black: tuple[list[tuple[float, float]], str] | None = None
        self._tail_black: tuple[list[tuple[float, float]], str] | None = None
        self._freeze: tuple[list[float], str] | None = None
        self._head_silence: tuple[float, str] | None = None
        self._frames: tuple[Any, str] | None = None

    def frames(self) -> tuple[Any, str]:
        """Sampled grayscale frames (or an error string), decoded once per run."""
        if self._frames is None:
            try:
                from pipeline.qa.frame_checks import read_gray_frames

                self._frames = (read_gray_frames(self.video_path), "")
            except Exception as error:  # noqa: BLE001 - reported per gate
                self._frames = (None, str(error) or type(error).__name__)
        return self._frames

    # -- probe views -------------------------------------------------------

    @property
    def video_ready(self) -> bool:
        """True when the delivered video exists and a usable probe exists."""
        return self.probe is not None and bool(self.video_path)

    def stream(self, codec_type: str) -> dict | None:
        if not self.probe:
            return None
        for stream in self.probe.get("streams", []):
            if stream.get("codec_type") == codec_type and stream.get("index") is not None:
                if codec_type != "video" or not stream.get("disposition", {}).get("attached_pic"):
                    return stream
        return None

    @property
    def video_stream(self) -> dict | None:
        return self.stream("video")

    @property
    def audio_stream(self) -> dict | None:
        return self.stream("audio")

    @property
    def video_duration(self) -> float | None:
        if self._video_duration is None and self.probe:
            stream = self.video_stream
            for candidate in (
                _number_or(stream.get("duration"), 0.0) if stream else None,
                _number_or(self.probe.get("format", {}).get("duration"), 0.0),
            ):
                if candidate and candidate > 0.0:
                    self._video_duration = candidate
                    break
        return self._video_duration

    @property
    def audio_duration(self) -> float | None:
        if self._audio_duration is None:
            # The supplied master is the authority when there is one: a
            # delivered file whose muxed audio is shorter than the master it
            # was built from is exactly the desync this gate exists to catch.
            supplied = self.context.audio_path
            if supplied:
                measured = _probe_duration(supplied)
                if measured and measured > 0.0:
                    self._audio_duration = measured
        if self._audio_duration is None and self.probe:
            stream = self.audio_stream
            value = _number_or(stream.get("duration"), 0.0) if stream else 0.0
            if value > 0.0:
                self._audio_duration = value
        return self._audio_duration

    @property
    def fps(self) -> float | None:
        if self._fps is None and self.probe:
            stream = self.video_stream
            if stream:
                self._fps = _rational(stream.get("avg_frame_rate")) or _rational(
                    stream.get("r_frame_rate")
                )
        return self._fps

    @staticmethod
    def start_time(stream: dict | None) -> float | None:
        if not stream or stream.get("start_time") in (None, "N/A"):
            return None
        return _number_or(stream.get("start_time"), 0.0)

    # -- lazily measured values -------------------------------------------

    def loudness(self) -> tuple[dict | None, str]:
        """The loudness measurement plus a source description."""
        if self._loudness is not None:
            return self._loudness, self._loudness_source
        if not self.video_ready or self.audio_stream is None:
            return None, ""
        try:
            self._loudness = measure_loudness(self.video_path)
            self._loudness_source = "measured from the delivered video's audio track"
        except Exception as error:  # noqa: BLE001 - surfaced in the gate
            self._loudness, self._loudness_source = None, f"loudness measurement failed: {error}"
        return self._loudness, self._loudness_source

    def black_intervals(self) -> tuple[list[tuple[float, float]], str]:
        if self._black is None:
            state: list[tuple[float, float]] = []
            error = ""
            if not self.video_ready:
                error = "no delivered video to analyse"
            else:
                try:
                    state = detect_black_intervals(self.video_path)
                except Exception as run_error:  # noqa: BLE001
                    state, error = [], str(run_error)
            self._black = (state, error)
        return self._black

    def tail_black_intervals(self) -> tuple[list[tuple[float, float]], str]:
        """Short black stretches used only by the final-sample gate."""
        if self._tail_black is None:
            state: list[tuple[float, float]] = []
            error = ""
            if not self.video_ready:
                error = "no delivered video to analyse"
            else:
                try:
                    state = detect_black_intervals(
                        self.video_path, min_duration=BLACK_TAIL_MIN_DURATION
                    )
                except Exception as run_error:  # noqa: BLE001
                    state, error = [], str(run_error)
            self._tail_black = (state, error)
        return self._tail_black

    def freeze_starts(self) -> tuple[list[float], str]:
        if self._freeze is None:
            state: list[float] = []
            error = ""
            if not self.video_ready:
                error = "no delivered video to analyse"
            else:
                try:
                    state = detect_freeze_starts(self.video_path)
                except Exception as run_error:  # noqa: BLE001
                    state, error = [], str(run_error)
            self._freeze = (state, error)
        return self._freeze

    def head_silence(self) -> tuple[float, str]:
        if self._head_silence is None:
            state, error = 0.0, ""
            if self.audio_stream is not None and self.video_ready:
                try:
                    state = measure_head_silence(self.video_path)
                except Exception as run_error:  # noqa: BLE001
                    state, error = 0.0, str(run_error)
            self._head_silence = (state, error)
        return self._head_silence


def _rational(value: Any) -> float | None:
    """Parse an ffmpeg rational like ``30/1`` or ``2997/100``."""
    if not value or value in ("0/0", "N/A"):
        return None
    try:
        if isinstance(value, str) and "/" in value:
            numerator, denominator = value.split("/", 1)
            denominator_value = float(denominator)
            if denominator_value == 0:
                return None
            return float(numerator) / denominator_value
        return float(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Gate plumbing
# ---------------------------------------------------------------------------

_GATE_SEVERITY: dict[str, str] = {}


def _gate(name: str):
    """Wrap a gate so a crash still produces a collected, named result."""

    def decorate(fn: Callable[[_QaInputs], GateResult]) -> Callable[[_QaInputs], GateResult]:
        @functools.wraps(fn)
        def wrapper(inputs: _QaInputs) -> GateResult:
            try:
                return fn(inputs)
            except Exception as error:  # noqa: BLE001 - never lose a gate
                return GateResult(
                    name,
                    False,
                    NOT_MEASURED,
                    "gate raised an exception; see detail",
                    f"{name} gate raised: {error}",
                    _default_severity(name, _GATE_SEVERITY.get(name, "error")),
                )

        wrapper.gate_name = name  # type: ignore[attr-defined]
        return wrapper

    return decorate


def _not_measured(name: str, expected: str, detail: str) -> GateResult:
    """Explicit 'input unavailable' result: never a fabricated pass.

    ``passed=False`` records that nothing was measured; the warning severity
    keeps this advisory so a legacy report lacking a newer input is not
    silently turned into a hard failure by the scheduler.
    """
    return GateResult(name, False, NOT_MEASURED, expected, detail, _default_severity(name, "warning"))


def _default_severity(name: str, fallback: str) -> str:
    """Hard blockers stay errors when unmeasured unless ``QA_ALLOW_SOFT_GATES`` relaxes them."""
    return "error" if name in HARD_BLOCKERS and hard_gates_enabled() else fallback


def _hard_unavailable(name: str, expected: str, detail: str) -> GateResult:
    """The delivered video itself is unusable: fail hard, measure nothing."""
    return GateResult(name, False, NOT_MEASURED, expected, detail, "error")


def _video_missing(inputs: _QaInputs) -> str:
    if not inputs.video_path and inputs.probe is None:
        return "no video_path was supplied and no precomputed probe was given"
    return f"the delivered video at '{inputs.video_path}' {inputs.probe_error}"


def _severity(name: str, severity: str) -> str:
    """Record a gate's severity before it runs."""
    _GATE_SEVERITY[name] = severity
    return severity


# ---------------------------------------------------------------------------
# AUDIO gates
# ---------------------------------------------------------------------------


@_gate("audio.loudness")
def _gate_audio_loudness(inputs: _QaInputs) -> GateResult:
    name = "audio.loudness"
    target = inputs.context.target_loudness
    expected = f"integrated loudness within ±{Loudness_tolerans:.1f} LU of {target:+.1f} LUFS"
    if not inputs.video_ready and inputs.context.loudness is None:
        return _hard_unavailable(name, expected, _video_missing(inputs))
    measurement, source = inputs.loudness()
    if not measurement:
        return _hard_unavailable(
            name,
            expected,
            f"no loudness measurement available ({source or 'no audio to analyse'}); "
            "run the mixdown loudness pass and supply QaContext.loudness",
        )
    integrated = _number_or(measurement.get("integrated_lufs"), measurement.get("input_i"))
    panel = f"{integrated:+.2f} LUFS ({source})"
    if not math.isfinite(integrated):
        return GateResult(
            name, False, panel, expected, "integrated loudness is not usable (-inf)", "error"
        )
    delta = integrated - target
    passed = abs(delta) <= Loudness_tolerans
    return GateResult(
        name,
        passed,
        panel,
        expected,
        f"measured value is {delta:+.2f} LU {'within' if passed else 'outside'} tolerance",
        "error",
    )


@_gate("audio.true_peak")
def _gate_audio_true_peak(inputs: _QaInputs) -> GateResult:
    name = "audio.true_peak"
    target = inputs.context.target_true_peak
    limit = target + TRUE_PEAK_TOLERANCE
    expected = f"true peak <= {limit:+.1f} dBTP"
    if not inputs.video_ready and inputs.context.loudness is None:
        return _hard_unavailable(name, expected, _video_missing(inputs))
    measurement, source = inputs.loudness()
    if not measurement:
        return _hard_unavailable(
            name,
            expected,
            f"no loudness measurement available ({source or 'no audio to analyse'}); "
            "run the mixdown loudness pass and supply QaContext.loudness",
        )
    true_peak = _number_or(measurement.get("true_peak_db"), measurement.get("input_tp"))
    panel = f"{true_peak:+.2f} dBTP ({source})"
    if not math.isfinite(true_peak):
        return GateResult(
            name, False, panel, expected, "true peak is not usable (-inf)", "error"
        )
    passed = true_peak <= limit
    return GateResult(name, passed, panel, expected, "", "error")


@_gate("audio.voice_drift")
def _gate_voice_drift(inputs: _QaInputs) -> GateResult:
    name = "audio.voice_drift"
    expected = f"worst speaker similarity >= {DEFAULT_DRIFT_THRESHOLD}"
    drift = inputs.context.drift
    if not drift:
        return _not_measured(
            name,
            expected,
            "WARN missing input: no drift report was supplied, so voice consistency is unverified; "
            "run the voice drift scorer and supply QaContext.drift",
        )
    threshold = _number_or(drift.get("threshold"), DEFAULT_DRIFT_THRESHOLD)
    # The drift report now measures speaker SIMILARITY (1.0 = same speaker),
    # so the gate is a floor, not a ceiling. Read the current key first and
    # fall back to the legacy name for reports from an older build.
    similarity = _number_or(
        drift.get("min_similarity"),
        _number_or(drift.get("score"), _number_or(drift.get("max_distance"), None)),
    )
    if similarity is None:
        return _not_measured(
            name,
            expected,
            f"WARN missing input: the supplied drift report has no similarity value: {sorted(drift)}",
        )
    passed = similarity >= threshold
    method = str(drift.get("method", "")) or "unknown"
    return GateResult(
        name,
        passed,
        f"worst speaker similarity {similarity:.3f} ({method})",
        expected,
        f"threshold {threshold:.3f} from the drift report",
        "error",
    )


@_gate("audio.alignment")
def _gate_alignment(inputs: _QaInputs) -> GateResult:
    name = "audio.alignment"
    expected = "script_ratio >= 0.98"
    alignment = inputs.context.alignment
    if not alignment:
        return _not_measured(
            name,
            expected,
            "WARN missing input: no word alignment was supplied, so script/audio match is unverified; "
            "align the narration and supply QaContext.alignment",
        )
    ratio = _number_or(alignment.get("script_ratio"), alignment.get("ratio"))
    if ratio is None:
        return _not_measured(
            name,
            expected,
            f"WARN missing input: the supplied alignment has no script_ratio: {sorted(alignment)}",
        )
    passed = ratio >= 0.98
    return GateResult(
        name,
        passed,
        f"script_ratio {ratio:.3f}",
        expected,
        "" if passed else "the spoken narration does not match its script",
        "error",
    )


@_gate("audio.head_silence")
def _gate_head_silence(inputs: _QaInputs) -> GateResult:
    name = "audio.head_silence"
    expected = f"<= {int(HEAD_SILENCE_BUDGET_SECONDS * 1000)} ms of silence before the first speech"
    if not inputs.video_ready and inputs.context.audio_path is None:
        return _hard_unavailable(name, expected, _video_missing(inputs))
    if inputs.audio_stream is None:
        return _not_measured(
            name,
            expected,
            "the delivered video has no audio stream (see audio.present)",
        )
    silence, error = inputs.head_silence()
    if error:
        return _not_measured(name, expected, f"silencedetect failed: {error}")
    passed = silence <= HEAD_SILENCE_BUDGET_SECONDS
    measured = f"{int(round(silence * 1000))} ms before the first speech"
    return GateResult(name, passed, measured, expected, "", "warning")


@_gate("audio.present")
def _gate_audio_present(inputs: _QaInputs) -> GateResult:
    name = "audio.present"
    expected = "a decoded audio stream in the delivered video"
    if not inputs.video_ready:
        return _hard_unavailable(name, expected, _video_missing(inputs))
    audio = inputs.audio_stream
    if audio is None:
        return GateResult(
            name, False, "no audio stream", expected, "the build must be blocked", "error"
        )
    codec = audio.get("codec_name", "unknown")
    channels = _number_or(audio.get("channels"), 0)
    panelling = f"{codec}, {int(channels)} channel(s), {audio.get('sample_rate', '?')} Hz"
    return GateResult(name, True, panelling, expected, "", "error")


# ---------------------------------------------------------------------------
# SYNC gates
# ---------------------------------------------------------------------------


@_gate("sync.duration_delta")
def _gate_duration_delta(inputs: _QaInputs) -> GateResult:
    name = "sync.duration_delta"
    tolerance = 1.0 / max(float(inputs.context.frame_rate), 1.0)
    expected = f"audio and video durations within {tolerance:.4f}s (1 frame at {inputs.context.frame_rate} fps)"
    if not inputs.video_ready:
        return _hard_unavailable(name, expected, _video_missing(inputs))
    video_duration = inputs.video_duration
    audio_duration = inputs.audio_duration
    if not video_duration:
        return _hard_unavailable(name, expected, "the video duration could not be read")
    if audio_duration is None or audio_duration <= 0.0:
        return _not_measured(
            name,
            expected,
            "the video has no audio stream to compare (see audio.present)",
        )
    delta = video_duration - audio_duration
    passed = abs(delta) <= tolerance
    measured = (
        f"video {video_duration:.3f}s vs audio {audio_duration:.3f}s (delta {delta:+.3f}s)"
    )
    detail = ""
    if inputs.context.audio_path:
        detail = f"compared against the supplied master {inputs.context.audio_path}"
    return GateResult(name, passed, measured, expected, detail, "error")


@_gate("sync.stream_start")
def _gate_stream_start(inputs: _QaInputs) -> GateResult:
    name = "sync.stream_start"
    expected = f"both stream start times ~0.000s (slack {STREAM_START_SLACK_SECONDS:g}s)"
    if not inputs.video_ready:
        return _hard_unavailable(name, expected, _video_missing(inputs))
    video_start = _QaInputs.start_time(inputs.video_stream)
    audio_start = _QaInputs.start_time(inputs.audio_stream)
    if video_start is None and audio_start is None:
        return _not_measured(
            name, expected, "the probe carried no start_time for either stream"
        )
    if video_start is None or audio_start is None:
        return _not_measured(
            name,
            expected,
            "the probe carried no start_time for the "
            + ("video" if video_start is None else "audio")
            + " stream",
        )
    passed = video_start <= STREAM_START_SLACK_SECONDS and audio_start <= STREAM_START_SLACK_SECONDS
    measured = f"video start {video_start:.3f}s, audio start {audio_start:.3f}s"
    return GateResult(name, passed, measured, expected, "", "error")


@_gate("sync.caption_coverage")
def _gate_caption_coverage(inputs: _QaInputs) -> GateResult:
    name = "sync.caption_coverage"
    expected = ">= 98% of spoken words covered by a caption window"
    alignment = inputs.context.alignment
    script = inputs.context.script
    if not alignment and not script:
        return _not_measured(
            name,
            expected,
            "neither a word alignment nor a narration script was supplied",
        )
    captions = _safe_captions(inputs)
    if captions is None:
        return _not_measured(name, expected, "an unusable caption entry made coverage undefined")

    words = _alignment_words(alignment) if alignment else []
    use_timings = bool(words) and not any(
        math.isnan(start) or math.isnan(end) for start, end, _text in words
    )
    if not words:
        words_text = _word_tokens(script)
        covered = sum(
            1
            for word in words_text
            if any(word in _word_tokens(caption_text) for caption_text, _s, _e in captions)
        )
        total = len(words_text)
    else:
        total = len(words)
        if use_timings:
            tolerance = 0.05
            covered = 0
            for start, end, _text in words:
                if any(
                    caption_start - tolerance <= start
                    and end <= caption_end + tolerance
                    for _text, caption_start, caption_end in captions
                ):
                    covered += 1
        else:
            covered = sum(
                1
                for _start, _end, word_text in words
                if any(
                    token in _word_tokens(caption_text)
                    for token in _word_tokens(word_text)
                    for _text, _s, _e in captions
                )
            )
    if total == 0:
        return _not_measured(name, expected, "the alignment/script contained no words to cover")
    ratio = covered / total
    measured = f"{ratio:.0%} ({covered}/{total} words) covered"
    passed = ratio >= 0.98
    return GateResult(name, passed, measured, expected, "", "error")


@_gate("sync.caption_overlap")
def _gate_caption_overlap(inputs: _QaInputs) -> GateResult:
    name = "sync.caption_overlap"
    expected = "captions strictly ordered and non-overlapping"
    captions = _safe_captions(inputs)
    if captions is None:
        return _not_measured(name, expected, "an unusable caption entry made ordering undefined")
    if not captions:
        return _not_measured(
            name,
            expected,
            "no captions were supplied; caption cards are required for word-level sync",
        )
    previous_end = -1.0
    for index, (text, start, end) in enumerate(captions):
        if start < previous_end - 1e-6:
            label = _caption_label(index, text)
            return GateResult(
                name,
                False,
                f"caption {label} starts at {start:.3f}s before the previous ends at {previous_end:.3f}s",
                expected,
                "",
                "error",
            )
        previous_end = end
    return GateResult(
        name,
        True,
        f"{len(captions)} captions strictly ordered",
        expected,
        "",
        "error",
    )


@_gate("sync.caption_duration")
def _gate_caption_duration(inputs: _QaInputs) -> GateResult:
    name = "sync.caption_duration"
    expected = f"every caption on screen <= {CAPTION_MAX_ON_SCREEN_SECONDS:.1f}s"
    captions = _safe_captions(inputs)
    if captions is None:
        return _not_measured(name, expected, "an unusable caption entry made durations undefined")
    if not captions:
        return _not_measured(name, expected, "no captions were supplied")
    longest, worst_text = max(
        ((end - start, text) for text, start, end in captions), key=lambda pair: pair[0]
    )
    passed = longest <= CAPTION_MAX_ON_SCREEN_SECONDS
    measured = f"longest caption {longest:.2f}s"
    return GateResult(
        name,
        passed,
        measured,
        expected,
        "" if passed else f"a stale caption reads as a broken video ({_caption_label(0, worst_text)})",
        "error",
    )


@_gate("sync.hook_timing")
def _gate_hook_timing(inputs: _QaInputs) -> GateResult:
    name = "sync.hook_timing"
    hook_end = inputs.context.hook_audio_end
    duration = float(inputs.context.target_duration or 0.0)
    # The research is blunt about where the drop happens: 50-60% of viewers
    # leave inside the first three seconds, so the spoken hook has to land
    # inside that cliff. It also must not eat the video.
    deadline = HOOK_DELIVERY_LIMIT_SECONDS
    share_limit = HOOK_MAX_VIDEO_SHARE * duration if duration > 0 else None
    expected = f"hook fully delivered by {deadline:.1f}s"
    if share_limit is not None:
        expected += f" and within {HOOK_MAX_VIDEO_SHARE:.0%} of the video ({share_limit:.1f}s)"
    if hook_end <= 0.0:
        return _not_measured(
            name,
            expected,
            "no hook audio end time was supplied (QaContext.hook_audio_end)",
        )
    breaches = []
    if hook_end > deadline + 1e-6:
        breaches.append(f"hook ends at {hook_end:.2f}s, past the {deadline:.1f}s cliff")
    if share_limit is not None and hook_end > share_limit + 1e-6:
        breaches.append(
            f"hook takes {hook_end:.2f}s, over {HOOK_MAX_VIDEO_SHARE:.0%} of the video"
        )
    return GateResult(
        name,
        not breaches,
        f"hook audio ends at {hook_end:.2f}s",
        expected,
        "; ".join(breaches),
        "error",
    )


# ---------------------------------------------------------------------------
# VIDEO gates
# ---------------------------------------------------------------------------


@_gate("video.resolution")
def _gate_resolution(inputs: _QaInputs) -> GateResult:
    name = "video.resolution"
    context = inputs.context
    expected = f"exactly {context.width}x{context.height}"
    if not inputs.video_ready:
        return _hard_unavailable(name, expected, _video_missing(inputs))
    stream = inputs.video_stream
    width = int(_number_or(stream.get("width"), 0))
    height = int(_number_or(stream.get("height"), 0))
    measured = f"{width}x{height}"
    passed = (width, height) == (context.width, context.height)
    return GateResult(name, passed, measured, expected, "", "error")


@_gate("video.fps")
def _gate_fps(inputs: _QaInputs) -> GateResult:
    name = "video.fps"
    target = float(inputs.context.frame_rate)
    expected = f"within 0.5 fps of {target:g}"
    if not inputs.video_ready:
        return _hard_unavailable(name, expected, _video_missing(inputs))
    fps = inputs.fps
    if fps is None:
        return _hard_unavailable(name, expected, "the frame rate could not be read")
    measured = f"{fps:.2f} fps"
    passed = abs(fps - target) <= 0.5
    return GateResult(name, passed, measured, expected, "", "error")


@_gate("video.duration")
def _gate_video_duration(inputs: _QaInputs) -> GateResult:
    name = "video.duration"
    context = inputs.context
    expected = f"within {context.min_duration:.1f}s..{context.max_duration:.1f}s"
    if not inputs.video_ready:
        return _hard_unavailable(name, expected, _video_missing(inputs))
    duration = inputs.video_duration
    if not duration:
        return _hard_unavailable(name, expected, "the video duration could not be read")
    passed = context.min_duration <= duration <= context.max_duration
    return GateResult(name, passed, f"{duration:.2f}s", expected, "", "error")


@_gate("video.black_frames")
def _gate_black_frames(inputs: _QaInputs) -> GateResult:
    name = "video.black_frames"
    expected = (
        f"no black interval >= 0.4s "
        f"(blackdetect d=0.4, pix_th={BLACK_PIX_TH:g})"
    )
    if not inputs.video_ready:
        return _hard_unavailable(name, expected, _video_missing(inputs))
    intervals, error = inputs.black_intervals()
    if error:
        return _not_measured(name, expected, f"blackdetect failed: {error}")
    passed = not intervals
    if passed:
        measured = "0 black intervals"
        detail = ""
    else:
        longest = max(intervals, key=lambda interval: interval[1] - interval[0])
        measured = f"{len(intervals)} black interval(s), longest {longest[1] - longest[0]:.2f}s"
        detail = (
            f"dead black at {longest[0]:.2f}s..{longest[1]:.2f}s — the render lane failed here"
        )
    return GateResult(name, passed, measured, expected, detail, "error")


@_gate("video.final_black")
def _gate_final_black(inputs: _QaInputs) -> GateResult:
    """A black interval that reaches the end of the video is a dead final sample.

    Ordinary reveal transitions dip through black for a fraction of a second in
    the middle of the edit; that is legitimate and is covered by
    ``video.black_frames``. An interval that still holds at the last frame is
    different: the renderer never fades out after the final scene, so a black
    tail means the edit failed to fill the end of the timeline. The old report
    only measured the *start* of black stretches and called them warnings, so a
    fully black ending shipped as READY_FOR_REVIEW.

    The search window is shorter than ``video.black_frames`` so a sub-0.4s tail
    is caught, and the pixel threshold is conservative so a dark non-black
    ending is not called dead. A near-black ending whose pixels are
    indistinguishable from true black remains outside what a pixel threshold
    can prove; that limit is reported rather than hidden.
    """
    name = "video.final_black"
    expected = (
        f"no black interval reaching the end of the video stream "
        f"(blackdetect d={BLACK_TAIL_MIN_DURATION:g}, pix_th={BLACK_PIX_TH:g}; "
        f"within {BLACK_TAIL_END_SLACK_SECONDS:g}s of the stream duration)"
    )
    if not inputs.video_ready:
        return _hard_unavailable(name, expected, _video_missing(inputs))
    # blackdetect reports times on the video stream. Comparing black_end to the
    # container duration misses a tail when the audio bed runs longer than the
    # picture, so use the video stream's duration and a short search window.
    intervals, error = inputs.tail_black_intervals()
    if error:
        return _not_measured(name, expected, f"blackdetect failed: {error}")
    duration = inputs.video_duration
    if not duration:
        return _not_measured(name, expected, "the video stream duration could not be read")
    cutoff = duration - BLACK_TAIL_END_SLACK_SECONDS
    tails = [pair for pair in intervals if pair[1] >= cutoff and pair[1] > pair[0]]
    if tails:
        start, end = max(tails, key=lambda pair: pair[1] - pair[0])
        return GateResult(
            name,
            False,
            f"dead black {start:.2f}s..{end:.2f}s at the end of the {duration:.2f}s video",
            expected,
            "the render did not fill the end of the timeline",
            "error",
        )
    return GateResult(
        name,
        True,
        f"no black interval reaches the end of the {duration:.2f}s video stream",
        expected,
        "",
        "error",
    )


@_gate("video.frozen_frames")
def _gate_frozen_frames(inputs: _QaInputs) -> GateResult:
    name = "video.frozen_frames"
    expected = "no frozen interval >= 1.0s (freezedetect n=-50dB, d=1.0)"
    if not inputs.video_ready:
        return _hard_unavailable(name, expected, _video_missing(inputs))
    starts, error = inputs.freeze_starts()
    if error:
        return _not_measured(name, expected, f"freezedetect failed: {error}")
    passed = not starts
    if passed:
        measured = "0 frozen intervals"
        detail = ""
    else:
        measured = f"{len(starts)} frozen interval(s), first at {starts[0]:.2f}s"
        detail = f"frozen scene from {starts[0]:.2f}s — a frozen scene fails content QA"
    return GateResult(name, passed, measured, expected, detail, "error")


@_gate("video.static_shot")
def _gate_static_shot(inputs: _QaInputs) -> GateResult:
    name = "video.static_shot"
    context = inputs.context
    budget = context.max_static_shot_seconds
    expected = (
        f"static shots <= {budget:.1f}s (moving shots may overrun by "
        f"{MAX_STATIC_SHOT_SLACK_SECONDS:.1f}s)"
    )
    if not context.shot_plan:
        return _not_measured(
            name,
            expected,
            "no shot plan was supplied; supply QaContext.shot_plan to enforce pacing",
        )
    shots = _shot_entries(context.shot_plan)
    if not shots:
        return _hard_unavailable(name, expected, "the supplied shot plan contains no shots")
    worst_index, worst_duration, worst_motion = max(
        (
            (index, duration, motion)
            for index, shot in enumerate(shots)
            for motion in [_shot_motion(shot)]
            for duration in [_shot_field(shot, "start", "start_time")]
            if duration is not None
        ),
        key=lambda trio: -1.0,
    )
    # compute durations directly (max() above cannot order on missing keys)
    durations = []
    for index, shot in enumerate(shots):
        start = _shot_field(shot, "start", "start_time")
        end = _shot_field(shot, "end", "end_time")
        if start is not None and end is not None:
            durations.append((index, end - start, _shot_motion(shot)))
    if not durations:
        return _hard_unavailable(name, expected, "the supplied shots have no start/end timings")
    worst_index, worst_duration, worst_motion = max(durations, key=lambda trio: trio[1])
    limit = budget + (MAX_STATIC_SHOT_SLACK_SECONDS if worst_motion != "static" else 0.0)
    passed = worst_duration <= budget or (
        worst_motion != "static" and worst_duration <= budget + MAX_STATIC_SHOT_SLACK_SECONDS
    )
    measured = (
        f"longest shot {worst_duration:.2f}s ({worst_motion}, shot {worst_index}), "
        f"budget {limit:.1f}s"
    )
    return GateResult(name, passed, measured, expected, "", "error")


@_gate("video.shot_coverage")
def _gate_shot_coverage(inputs: _QaInputs) -> GateResult:
    name = "video.shot_coverage"
    expected = f"shots cover the timeline contiguously (gap <= {SHOT_COVER_GAP_SECONDS:g}s)"
    if not inputs.context.shot_plan:
        return _not_measured(
            name,
            expected,
            "no shot plan was supplied; supply QaContext.shot_plan to enforce pacing",
        )
    shots = _shot_entries(inputs.context.shot_plan)
    if not shots:
        return _hard_unavailable(name, expected, "the supplied shot plan contains no shots")
    windows = []
    for shot in shots:
        start = _shot_field(shot, "start", "start_time")
        end = _shot_field(shot, "end", "end_time")
        if start is not None and end is not None:
            windows.append((start, end))
    if not windows:
        return _hard_unavailable(name, expected, "the supplied shots have no start/end timings")
    if not inputs.video_ready or not inputs.video_duration:
        return _not_measured(
            name,
            expected,
            "the delivered video duration is unknown, so the timeline end cannot be verified",
        )
    windows.sort()
    duration = inputs.video_duration
    timeline_end = windows[-1][1]
    if windows[0][0] > SHOT_COVER_GAP_SECONDS:
        return GateResult(
            name,
            False,
            f"timeline starts at {windows[0][0]:.2f}s",
            expected,
            "no shot covers the video opening",
            "error",
        )
    for (previous_start, previous_end), (start, _end) in zip(windows, windows[1:]):
        if start - previous_end > SHOT_COVER_GAP_SECONDS:
            return GateResult(
                name,
                False,
                f"gap {start - previous_end:.2f}s after {previous_end:.2f}s",
                expected,
                "the shot plan leaves the timeline uncovered",
                "error",
            )
    if timeline_end < duration - SHOT_COVER_GAP_SECONDS:
        return GateResult(
            name,
            False,
            f"shots end at {timeline_end:.2f}s, video runs {duration:.2f}s",
            expected,
            "the final video seconds have no shot",
            "error",
        )
    return GateResult(
        name,
        True,
        f"covers 0.0s..{timeline_end:.2f}s of the {duration:.2f}s video",
        expected,
        _covered_counti(shots, windows),
        "error",
    )


def _covered_counti(shots: list[dict], windows: list[tuple[float, float]]) -> str:
    """Detail string naming any shots that were excluded from coverage."""
    if len(windows) != len(shots):
        return f"{len(shots) - len(windows)} shot(s) had no timings and were ignored"
    return f"{len(windows)} contiguous shots"


# ---------------------------------------------------------------------------
# CAPTIONS / UI gates
# ---------------------------------------------------------------------------


@_gate("captions.hook_present")
def _gate_hook_present(inputs: _QaInputs) -> GateResult:
    name = "captions.hook_present"
    expected = "a non-empty on-screen hook of at most 8 words"
    hook = inputs.context.on_screen_hook.strip()
    if not hook:
        return GateResult(
            name, False, "no on-screen hook", expected, "the hook card is required", "error"
        )
    words = len(_word_tokens(hook))
    passed = words <= 8
    return GateResult(
        name, passed, f"{words} words", expected, "" if passed else "hook is too long", "error"
    )


@_gate("captions.hook_readable")
def _gate_hook_readable(inputs: _QaInputs) -> GateResult:
    name = "captions.hook_readable"
    expected = "3-6 words ideal; 2-8 words acceptable"
    hook = inputs.context.on_screen_hook.strip()
    if not hook:
        return _not_measured(
            name, expected, "no on-screen hook was supplied (see captions.hook_present)"
        )
    words = len(_word_tokens(hook))
    passed = 2 <= words <= 8
    return GateResult(
        name,
        passed,
        f"{words} words",
        expected,
        "" if passed else "outside the researched readable range",
        "warning",
    )


@_gate("captions.max_lines")
def _gate_caption_lines(inputs: _QaInputs) -> GateResult:
    name = "captions.max_lines"
    expected = f"no caption wraps to more than {CAPTION_MAX_LINES} lines at {CAPTION_WRAP_CHAR_BUDGET} chars/line"
    captions = _safe_captions(inputs)
    if captions is None:
        return _not_measured(name, expected, "an unusable caption entry made wrapping undefined")
    if not captions:
        return _not_measured(name, expected, "no captions were supplied")
    worst_text, worst_lines = max(
        ((text, _wrapped_line_count(text)) for text, _s, _e in captions), key=lambda p: p[1]
    )
    passed = worst_lines <= CAPTION_MAX_LINES
    detail = "" if passed else f"a long caption ({worst_text[:40]}...) is hard to read"
    return GateResult(
        name,
        passed,
        f"longest caption wraps to {worst_lines} line(s)",
        expected,
        detail,
        "warning",
    )


@_gate("captions.text_share")
def _gate_text_share(inputs: _QaInputs) -> GateResult:
    name = "captions.text_share"
    ceiling = CAPTION_TEXT_CHARS_PER_SECOND
    expected = f"caption characters per video second <= {ceiling:g}"
    captions = _safe_captions(inputs)
    if captions is None:
        return _not_measured(name, expected, "an unusable caption entry made the share undefined")
    if not captions:
        return _not_measured(name, expected, "no captions were supplied")
    duration = inputs.video_duration or 0.0
    if duration <= 0.0:
        return _not_measured(name, expected, "the video duration is unknown")
    characters = sum(len(text) for text, _s, _e in captions)
    rate = characters / duration
    passed = rate < ceiling
    measured = f"{rate:.1f} chars/s over {len(captions)} captions"
    return GateResult(name, passed, measured, expected, "", "warning")


@_gate("captions.safe_area")
def _gate_safe_area(inputs: _QaInputs) -> GateResult:
    name = "captions.safe_area"
    expected = (
        f"caption band above y={CAPTION_SAFE_BAND_MAX_Y} and clear of the right rail at x={CAPTION_SAFE_RIGHT_EDGE_X}"
    )
    style = inputs.context.caption_style
    if not style:
        return _not_measured(
            name,
            expected,
            "no caption style tokens; supply QaContext.caption_style (block centre + block height)",
        )
    # Only rendered extents can establish where glyphs actually landed.
    left = _style_number(style, "rendered_left_x")
    right = _style_number(style, "rendered_right_x")
    bottom = _style_number(style, "rendered_bottom_y")
    limit = _style_number(style, "safe_max_y")
    right_limit = _style_number(style, "safe_right_x")
    if left is None and right is None and bottom is None:
        left = _style_number(style, "left_x")
        right = _style_number(style, "right_x")
        centre = _style_number(style, "block_centre_y")
        height = _style_number(style, "block_height")
        if centre is not None and height is not None and height >= 0:
            bottom = centre + height / 2
        if limit is None:
            limit = _style_number(style, "max_height")
        if right_limit is None:
            right_limit = CAPTION_SAFE_RIGHT_EDGE_X
    if any(value is None or not math.isfinite(value) for value in (left, right, bottom, limit, right_limit)):
        return _not_measured(name, expected, "rendered caption extents and explicit safe boundaries are required")
    if (limit < 0 or limit > min(inputs.context.height, CAPTION_SAFE_BAND_MAX_Y)
            or right_limit < 0 or right_limit > min(inputs.context.width, CAPTION_SAFE_RIGHT_EDGE_X)):
        return _hard_unavailable(name, expected, "safe boundaries exceed frame or channel policy")
    breaches = []
    if limit is not None and bottom > limit + 0.5:
        breaches.append(f"band bottom y={bottom:.0f} passes y={limit:.0f}")
    if right is not None and right > right_limit + 0.5:
        breaches.append(
            f"band right edge x={right:.0f} crosses the right rail at x={right_limit}"
        )
    if left is not None and left < 0:
        breaches.append(f"band left edge x={left:.0f} is off frame")
    measured = f"band bottom y={bottom:.0f}"
    if left is not None:
        measured += f", left x={left:.0f}"
    if right is not None:
        measured += f", right x={right:.0f}"
    if limit is not None:
        measured += f" (limit y={limit:.0f})"
    passed = not breaches
    return GateResult(
        name,
        passed,
        measured,
        expected,
        "; ".join(breaches) if breaches else "inside the safe area",
        "error",
    )


def _style_number(style: dict, *names: str) -> float | None:
    for name in names:
        if name in style:
            try:
                return float(style[name])
            except (TypeError, ValueError):
                continue
    return None


# ---------------------------------------------------------------------------
# POLICY gates
# ---------------------------------------------------------------------------


@_gate("policy.duration_over_60")
def _gate_duration_over_60(inputs: _QaInputs) -> GateResult:
    name = "policy.duration_over_60"
    ceiling = inputs.context.max_duration
    expected = f"<= {ceiling:.1f}s (videos over 60s are globally blocked under a Content ID claim)"
    duration = inputs.video_duration
    if not duration:
        return _not_measured(
            name,
            expected,
            "no delivered video/probe duration was available to measure",
        )
    if duration > ceiling:
        claimed = inputs.context.content_id_claim
        detail = "an active Content ID claim makes a >60s video globally blocked" if claimed else ""
        severity = "error" if claimed else "warning"
        measured = (
            f"{duration:.2f}s with an active Content ID claim"
            if claimed
            else f"{duration:.2f}s"
        )
        return GateResult(name, False, measured, expected, detail, severity)
    return GateResult(name, True, f"{duration:.2f}s", expected, "", "warning")


@_gate("policy.banned_phrases")
def _gate_banned_phrases(inputs: _QaInputs) -> GateResult:
    name = "policy.banned_phrases"
    expected = "the narration contains none of %d banned phrases" % len(BANNED_PHRASES)
    script = inputs.context.script.strip()
    if not script:
        return _not_measured(
            name,
            expected,
            "no narration script was supplied (QaContext.script is required for the policy gate)",
        )
    lowered = script.lower()
    for phrase in BANNED_PHRASES:
        pattern = r"\b" + re.escape(phrase) + r"\b"
        if re.search(pattern, lowered):
            return GateResult(
                name,
                False,
                f"banned phrase '{phrase}' present",
                expected,
                "filler and platform-bait phrases destroy short-form retention",
                "error",
            )
    return GateResult(name, True, "none found", expected, "", "error")


@_gate("policy.rights")
def _gate_rights(inputs: _QaInputs) -> GateResult:
    name = "policy.rights"
    expected = "every asset has a stated licence and there is no active Content ID claim"
    context = inputs.context
    if context.content_id_claim:
        return GateResult(name, False, "active Content ID claim", expected, "resolve the claim before publishing", "error")
    licences = [
        str(item.get("license", "") if isinstance(item, dict) else item or "").strip().lower()
        for item in (context.asset_licenses or ())
    ]
    if not licences:
        return _not_measured(
            name, expected, "no asset licences were supplied; supply QaContext.asset_licenses (one entry per asset used)"
        )
    unlicensed = [i for i, value in enumerate(licences) if value in {"", "unknown", "unlicensed", "none"}]
    detail = f"assets without a stated licence: {unlicensed[:10]}" if unlicensed else ""
    return GateResult(name, not unlicensed, f"{len(licences) - len(unlicensed)}/{len(licences)} assets licensed", expected, detail, "error")


@_gate("video.hook_motion")
def _gate_hook_motion(inputs: _QaInputs) -> GateResult:
    name = "video.hook_motion"
    expected = "at least one visible change in the first 3 s (rendered frames)"
    if not inputs.video_ready:
        return _hard_unavailable(name, expected, _video_missing(inputs))
    frames, error = inputs.frames()
    if error:
        return _not_measured(name, expected, f"frame extraction failed: {error}")
    from pipeline.qa.frame_checks import visual_change_in_window

    result = visual_change_in_window(frames)
    if not result["measured"]:
        return _not_measured(name, expected, "the video is too short to compare frames")
    return GateResult(
        name, result["changed"], f"max frame delta {result['max_delta']}", expected,
        "" if result["changed"] else "the opening 3 s is a still image; add a cut, zoom or motion", "error",
    )


@_gate("video.pacing_variance")
def _gate_pacing_variance(inputs: _QaInputs) -> GateResult:
    name = "video.pacing_variance"
    expected = "shot lengths vary (no monotone pacing)"
    if not inputs.video_ready:
        return _not_measured(name, expected, _video_missing(inputs))
    frames, error = inputs.frames()
    if error:
        return _not_measured(name, expected, f"frame extraction failed: {error}")
    from pipeline.qa.frame_checks import pacing_report, shot_durations

    report = pacing_report(shot_durations(frames))
    if not report["measured"]:
        return _not_measured(name, expected, "no frames decoded")
    return GateResult(
        name, not report["monotone"], f"{report['shots']} shots, cv {report.get('cv')}", expected,
        "monotone pacing: vary shot length" if report["monotone"] else "", "warning",
    )


@_gate("captions.ui_overlap")
def _gate_ui_overlap(inputs: _QaInputs) -> GateResult:
    name = "captions.ui_overlap"
    expected = "caption and cover text clear of the Shorts UI overlay zones (rendered frames)"
    if not inputs.video_ready:
        return _not_measured(name, expected, _video_missing(inputs))
    from pipeline.qa import frame_checks as fc

    captions = _safe_captions(inputs) or []
    times = fc.sample_times([(start, end) for _text, start, end in captions])
    cover = str(inputs.context.cover_path or "").strip()
    if not times and not cover:
        return _not_measured(name, expected, "no captions or cover_path were supplied")
    hits: list[str] = []
    found = 0
    style = inputs.context.caption_style or {}
    band = style.get("caption_band") if isinstance(style, dict) else None
    caption_band = tuple(band) if isinstance(band, (list, tuple)) and len(band) == 2 else None
    try:
        for entry in fc.caption_boxes(inputs.video_path, times, caption_band=caption_band):
            found += entry["box"] is not None
            hits += [f"caption@{entry['at']}s:{zone}" for zone in entry["hits"]]
        if cover:
            result = fc.cover_box(cover)
            found += result["box"] is not None
            hits += [f"cover:{zone}" for zone in result["hits"]]
    except Exception as error:  # noqa: BLE001 - reported as unmeasured
        return _not_measured(name, expected, f"frame text check failed: {error}")
    if not found:
        return _not_measured(name, expected, "no outlined caption/cover text was detected in the sampled frames")
    return GateResult(
        name, not hits, f"{found} text box(es), {len(hits)} overlap(s)", expected,
        "; ".join(hits[:8]), "warning",
    )


def _safe_captions(inputs: _QaInputs) -> list[tuple[str, float, float]] | None:
    """Normalized captions, or None when any entry is unusable."""
    try:
        return [_normalized_caption(entry) for entry in (inputs.context.captions or [])]
    except (TypeError, ValueError, KeyError):
        return None


def _caption_label(index: int, text: str) -> str:
    return f"#{index + 1} '{text.strip()[:30]}'"


_GATE_SEVERITY.update(
    {
        "audio.head_silence": "warning",
        "captions.hook_readable": "warning",
        "captions.max_lines": "warning",
        "captions.text_share": "warning",
        "captions.safe_area": "warning",
        "policy.duration_over_60": "warning",
        "video.pacing_variance": "warning",
        "captions.ui_overlap": "warning",
    }
)

#: Every evaluated gate, in report order.
_GATES: tuple[Callable[[_QaInputs], GateResult], ...] = (
    _gate_audio_loudness,
    _gate_audio_true_peak,
    _gate_voice_drift,
    _gate_alignment,
    _gate_head_silence,
    _gate_audio_present,
    _gate_duration_delta,
    _gate_stream_start,
    _gate_caption_coverage,
    _gate_caption_overlap,
    _gate_caption_duration,
    _gate_hook_timing,
    _gate_resolution,
    _gate_fps,
    _gate_video_duration,
    _gate_black_frames,
    _gate_final_black,
    _gate_frozen_frames,
    _gate_static_shot,
    _gate_shot_coverage,
    _gate_hook_present,
    _gate_hook_readable,
    _gate_caption_lines,
    _gate_text_share,
    _gate_safe_area,
    _gate_duration_over_60,
    _gate_banned_phrases,
    _gate_rights,
    _gate_hook_motion,
    _gate_pacing_variance,
    _gate_ui_overlap,
)

GATE_NAMES: tuple[str, ...] = tuple(gate.gate_name for gate in _GATES)  # type: ignore[attr-defined]


def run_production_qa(context: QaContext, probe: dict | None = None) -> QaReport:
    """Evaluate every production gate against the delivered artifacts.

    ``probe`` optionally reuses an already-computed ffprobe JSON (the same
    shape :func:`probe_media` returns) so the video is probed only once.
    """
    inputs = _QaInputs(context, probe)
    gates = tuple(gate(inputs) for gate in _GATES)
    passed = all(gate.passed for gate in gates if gate.severity == "error")
    return QaReport(passed=passed, gates=gates)


def production_gate(ctx: GateContext) -> P1GateResult:
    """Run production checks on the requested video and retain their evidence."""
    import hashlib
    from dataclasses import replace
    from pipeline.qa.gates import GateResult as P1Result, Status
    try:
        path = Path(ctx.video_path)
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        digest = digest.hexdigest()
        supplied = ctx.extra.get("production_context")
        if supplied is None:
            supplied = QaContext(video_path=str(path))
        elif isinstance(supplied, dict):
            supplied = QaContext(**{**supplied, "video_path": str(path)})
        else:
            supplied = replace(supplied, video_path=str(path))
        report = run_production_qa(supplied)
        critical = set(HARD_BLOCKERS) if hard_gates_enabled() else {"video.black_frames", "video.final_black", "video.frozen_frames", "captions.safe_area"}
        unavailable = any(g.name in critical and g.status == "not_measured" for g in report.gates)
        failed = not report.passed or any(g.name in critical and not g.passed for g in report.gates)
        status = Status.ERROR if unavailable else Status.FAIL if failed else Status.PASS
        message = "Production QA " + status.value.lower()
        unmeasured = [g.name for g in report.gates if g.status == "not_measured"]
        if status == Status.PASS and unmeasured:
            # Missing inputs are surfaced, never reported as a clean pass.
            status, message = Status.WARN, "Production QA passed with unmeasured gates: " + ", ".join(unmeasured)
        return P1Result("production", status, message,
                        {"sha256": digest, "video_path": str(path), "measurements": report.to_dict(), "unmeasured": unmeasured}, True)
    except Exception as exc:
        return P1Result("production", Status.ERROR, str(exc), {"exception": repr(exc)}, True)
