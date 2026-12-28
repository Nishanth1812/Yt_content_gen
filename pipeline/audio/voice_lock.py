"""Voice-lock (speaker consistency) measurement for TTS narration.

Independent TTS API calls re-roll the synthetic voice, so narration assembled
from separately generated segments can change timbre mid-video. This module
measures that drift with a real speaker-verification embedding: every clip is
turned into a 256-dim speaker vector by ``resemblyzer.VoiceEncoder`` and two
clips are compared with the cosine *similarity* of those vectors.

Similarity scale (calibrated against the OpenRouter/Fish proxy):

===========  ==========================================================
``1.00``     identical audio (ceiling: two halves of the same file 0.963)
``0.965``    same text re-synthesised WITH a reference clip (0.957-0.977)
``0.85``     windows of one call: same voice, different words
``0.71``     same text re-synthesised WITHOUT a reference (0.664-0.751)
``0.62``     a different sentence from a different call (0.511-0.744)
===========  ==========================================================

``DEFAULT_DRIFT_THRESHOLD`` is therefore ``0.80``: it separates a locked voice
(0.96) from a re-rolled one (0.71) with margin on both sides, and still passes
the windows-of-one-call floor (0.854).

The MFCC-cosine measure this module used previously is kept *only* as a
graceful-degradation fallback: it measured phonetic content rather than
timbre (two halves of one file scored as maximally different), so it is used
only when ``resemblyzer``/``torch`` cannot be imported or the model cannot be
loaded. The encoder is loaded lazily and cached in ``_ENCODER``; importing
this module never imports ``torch``, never loads the model and never touches
the network.

If neither measure is usable the report is marked ``method="unavailable"``,
scores a perfect similarity and passes: a missing optional dependency must
never block a build.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from core.subprocess_runner import run_checked

try:
    import numpy as np

    _NUMPY_OK = True
except Exception:  # pragma: no cover - optional dependency guard
    np = None  # type: ignore[assignment]
    _NUMPY_OK = False

try:
    import librosa

    _LIBROSA_OK = True
except Exception:  # pragma: no cover - optional dependency guard
    librosa = None  # type: ignore[assignment]
    _LIBROSA_OK = False

try:
    import soundfile as sf

    _SOUNDFILE_OK = True
except Exception:  # pragma: no cover - optional dependency guard
    sf = None  # type: ignore[assignment]
    _SOUNDFILE_OK = False


#: Worst speaker similarity a narration may show before it is called drifted.
DEFAULT_DRIFT_THRESHOLD = 0.80

#: Method labels published on :class:`DriftReport`.
METHOD_SPEAKER = "speaker-embedding"
METHOD_MFCC = "mfcc-fallback"
METHOD_UNAVAILABLE = "unavailable"

_SAMPLE_RATE = 22050
_SPEAKER_SAMPLE_RATE = 16000
_N_MFCC = 20
_HOP_LENGTH = 512
_FFT_SIZE = 1024
_SILENCE_RMS = 0.005
#: Shorter buffers than this would be almost entirely zero padding inside
#: ``VoiceEncoder.embed_utterance`` and carry no usable timbre.
_MIN_EMBED_SECONDS = 0.15
_WINDOW_SECONDS = 2.0
_HOP_SECONDS = 1.0
_FFMPEG_FALLBACK = (
    os.environ.get("LOCALAPPDATA", "") + r"\Microsoft\WinGet\Packages"
    r"\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
    r"\ffmpeg-7.1.1-full_build\bin\ffmpeg.exe"
)
_REPO_ROOT = Path(__file__).resolve().parents[2]
_ANCHOR_CANDIDATES = ("voice_anchor.wav", "voice_anchor.mp3", "voice_anchor.m4a")
_ANCHOR_ENV_VAR = "PLOTFLICKS_VOICE_ANCHOR"

#: MFCC matrices are resized to this fixed frame count so that any clip
#: (2 s anchor, 0.5 s window, whole file) yields an equally sized feature
#: vector that can be cosine-compared regardless of its duration.
_PROFILE_FRAMES = 32

#: Lazily created ``resemblyzer.VoiceEncoder`` shared by every measurement.
_ENCODER: Any = None
#: Set once a load attempt failed so every later call fails fast.
_ENCODER_UNAVAILABLE = False


# ---------------------------------------------------------------------------
# Lazy speaker-encoder plumbing
# ---------------------------------------------------------------------------


def _preprocess_wav() -> Any | None:
    """Return ``resemblyzer.preprocess_wav`` without importing it eagerly."""
    try:
        from resemblyzer import preprocess_wav

        return preprocess_wav
    except Exception:  # pragma: no cover - optional dependency guard
        return None


def _voice_encoder() -> Any | None:
    """Return the cached speaker encoder, loading it on first use only."""
    global _ENCODER, _ENCODER_UNAVAILABLE
    if _ENCODER is not None:
        return _ENCODER
    if _ENCODER_UNAVAILABLE:
        return None
    try:
        from resemblyzer import VoiceEncoder

        _ENCODER = VoiceEncoder()
    except Exception as error:  # noqa: BLE001 - degrade to the MFCC measure
        _ENCODER_UNAVAILABLE = True
        _ENCODER = None
        print(
            "      Voice lock: speaker encoder unavailable "
            f"({error}); using the MFCC fallback"
        )
    return _ENCODER


def _features_available() -> bool:
    """True when the numpy/librosa fallback stack is importable and usable."""
    return _NUMPY_OK and _LIBROSA_OK


def _active_method() -> str:
    """Which measure this process can actually use for a drift report."""
    if _voice_encoder() is not None:
        return METHOD_SPEAKER
    if _features_available():
        return METHOD_MFCC
    return METHOD_UNAVAILABLE


def _ffmpeg_binary() -> str | None:
    """Locate an ffmpeg binary via env var, PATH, then the known absolute path."""
    candidate = os.getenv("FFMPEG_BINARY", "").strip()
    if candidate and Path(candidate).is_file():
        return candidate
    which = shutil.which("ffmpeg")
    if which:
        return which
    if Path(_FFMPEG_FALLBACK).is_file():
        return _FFMPEG_FALLBACK
    return None


# ---------------------------------------------------------------------------
# Public data types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class VoiceAnchor:
    """Reference voice clip used to pin the narration timbre."""

    audio_path: str
    reference_text: str = ""
    provider: str = ""
    model: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "audio_path": self.audio_path,
            "reference_text": self.reference_text,
            "provider": self.provider,
            "model": self.model,
        }


@dataclass(frozen=True)
class DriftReport:
    """Result of a voice-consistency measurement.

    Every number is a **speaker similarity** in ``0.0..1.0`` where ``1.0`` is
    "the same speaker". The field names are kept from the MFCC-distance era
    for compatibility, so read them like this:

    * ``score`` / ``min_similarity`` - the WORST (lowest) similarity seen.
      This is the number to compare against ``threshold``.
    * ``max_distance`` - legacy name, carries the same worst similarity as
      ``score`` (it is *not* a distance any more).
    * ``mean_distance`` / ``mean_similarity`` - legacy name / preferred name
      for the mean similarity across windows or adjacent pairs.
    * ``passed`` - True when the worst similarity is at or above
      ``threshold``.
    """

    score: float
    max_distance: float
    mean_distance: float
    window_count: int
    threshold: float
    anchor_path: str = ""
    method: str = METHOD_SPEAKER
    details: tuple[str, ...] = ()

    @property
    def min_similarity(self) -> float:
        """Worst (lowest) speaker similarity observed; 1.0 is a perfect lock."""
        return float(self.score)

    @property
    def mean_similarity(self) -> float:
        """Mean speaker similarity across the measured windows or pairs."""
        return float(self.mean_distance)

    @property
    def distance(self) -> float:
        """Legacy ``0..1`` drift distance for this report (``1 - similarity``)."""
        return float(min(max(1.0 - self.min_similarity, 0.0), 1.0))

    @property
    def passed(self) -> bool:
        """True when the worst similarity clears the threshold."""
        return self.min_similarity >= float(self.threshold)

    def to_dict(self) -> dict[str, Any]:
        return {
            "score": self.score,
            "min_similarity": self.min_similarity,
            "mean_similarity": self.mean_similarity,
            # Legacy keys kept so older consumers keep reading something sane.
            "max_distance": self.max_distance,
            "mean_distance": self.mean_distance,
            "window_count": self.window_count,
            "threshold": self.threshold,
            "anchor_path": self.anchor_path,
            "method": self.method,
            "details": list(self.details),
            "passed": self.passed,
        }


def _unavailable_report(threshold: float, anchor_path: str = "") -> DriftReport:
    """Report used when neither the speaker nor the MFCC measure can run."""

    return DriftReport(
        score=1.0,
        max_distance=1.0,
        mean_distance=1.0,
        window_count=0,
        threshold=float(threshold),
        anchor_path=anchor_path,
        method=METHOD_UNAVAILABLE,
        details=("drift-check-unavailable",),
    )


def _worst_report(
    threshold: float,
    anchor_path: str,
    method: str,
    details: Sequence[str],
) -> DriftReport:
    """Report for audio that could not be measured at all (worst similarity)."""

    return DriftReport(
        score=0.0,
        max_distance=0.0,
        mean_distance=0.0,
        window_count=0,
        threshold=float(threshold),
        anchor_path=anchor_path,
        method=method,
        details=tuple(details) or ("audio-undecodable",),
    )


# ---------------------------------------------------------------------------
# Decoding
# ---------------------------------------------------------------------------


def _to_float(samples: Any) -> Any:
    """Convert integer PCM samples to float in -1..1 using the dtype range."""
    array = np.asarray(samples)
    if array.dtype.kind in ("i", "u"):
        info = np.iinfo(array.dtype if array.dtype.kind == "i" else np.int32)
        array = array.astype(np.float64) / float(max(abs(info.min), info.max))
    return array.astype(np.float64)


def _mono_float(samples: Any) -> Any:
    """Collapse multi-channel audio to a single mono channel of floats."""
    array = np.asarray(samples, dtype=np.float64)
    if array.ndim > 1:
        array = array.mean(axis=tuple(range(array.ndim - 1)))
    return array


def _resample(samples: Any, sample_rate: int) -> Any:
    """Resample decoded audio to the analysis rate when librosa is available."""
    if sample_rate == _SAMPLE_RATE or librosa is None:
        return samples
    return librosa.resample(
        np.asarray(samples, dtype=np.float64),
        orig_sr=sample_rate,
        target_sr=_SAMPLE_RATE,
    )


def _ffmpeg_decode(path: Path) -> Any:
    """Decode audio via ffmpeg to a temp wav and return mono float samples."""
    ffmpeg = _ffmpeg_binary()
    if ffmpeg is None:
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="voice_lock_") as temp_dir:
            decoded = Path(temp_dir) / "decoded.wav"
            run_checked(
                [
                    ffmpeg,
                    "-y",
                    "-loglevel",
                    "error",
                    "-i",
                    str(path),
                    "-ac",
                    "1",
                    "-ar",
                    str(_SAMPLE_RATE),
                    str(decoded),
                ],
                timeout_s=60, label="voice lock decode",
            )
            data, source_rate = sf.read(str(decoded), dtype="float32")  # type: ignore[union-attr]
            return _resample(np.asarray(data, dtype=np.float64), int(source_rate))
    except Exception:
        # Includes SubprocessFailed / SubprocessTimeout: an undecodable clip keeps
        # the documented fail-closed result (scores 0.0 / "undecodable") instead
        # of aborting the voice-lock check.
        return None


def _load_samples(path: str | Path) -> Any:
    """Load an audio file as mono float samples at the analysis rate."""
    audio = Path(path)
    try:
        if not audio.is_file():
            return None
    except OSError:
        return None
    if librosa is not None:
        try:
            samples, _ = librosa.load(str(audio), sr=_SAMPLE_RATE, mono=True)
            return np.asarray(samples, dtype=np.float64)
        except Exception:
            pass
    try:
        data, source_rate = sf.read(str(audio), dtype="float32")  # type: ignore[union-attr]
        return _resample(_mono_float(np.asarray(data, dtype=np.float64)), int(source_rate))
    except Exception:
        pass
    return _ffmpeg_decode(audio)


# ---------------------------------------------------------------------------
# Features: MFCC fallback profile and speaker embedding
# ---------------------------------------------------------------------------


def _mfcc_vector(samples: Any) -> Any | None:
    """Fixed-size, mean-normalised MFCC profile for one audio buffer.

    The MFCC matrix is time-resized to ``_PROFILE_FRAMES`` frames and the
    loudness coefficient (index 0) is dropped, so the remaining flattened
    vector describes phonetic content (not timbre) and is comparable across
    durations. Used only when the speaker encoder is unavailable.
    """
    if librosa is None:
        return None
    try:
        matrix = librosa.feature.mfcc(  # type: ignore[union-attr]
            y=np.asarray(samples, dtype=np.float64),
            sr=_SAMPLE_RATE,
            n_mfcc=_N_MFCC,
            hop_length=_HOP_LENGTH,
            n_fft=_FFT_SIZE,
        )
    except Exception:
        return None
    matrix = np.asarray(matrix, dtype=np.float64)
    if matrix.size == 0:
        return None
    # Resize along the time axis to a fixed frame count.
    grid = np.linspace(0.0, 1.0, _PROFILE_FRAMES)
    source = np.linspace(0.0, 1.0, matrix.shape[1])
    resized = np.asarray(
        [np.interp(grid, source, row) for row in matrix], dtype=np.float64
    )
    # Drop the loudness coefficient, then mean-normalise each per-frame vector
    # (centre it across its coefficients) before flattening.
    resized = resized[1:]
    resized = resized - resized.mean(axis=0, keepdims=True)
    flat = resized.reshape(-1)
    flat = flat - flat.mean()
    return flat


def _normalise_16k(samples: Any) -> Any | None:
    """Peak-normalised 16 kHz mono buffer, or None for silence.

    ``preprocess_wav`` runs a VAD that removes everything it does not consider
    speech, which deletes music beds, tones and noise outright. When that
    happens the same signal is prepared here, without the trimmer, so the
    encoder still gets a real waveform instead of pure zero padding.
    """
    array = np.asarray(samples, dtype=np.float64).ravel()
    if array.size == 0:
        return None
    peak = float(np.max(np.abs(array)))
    if not np.isfinite(peak) or peak <= 1e-6:
        return None  # silence carries no timbre at all
    if _SAMPLE_RATE != _SPEAKER_SAMPLE_RATE and librosa is not None:
        array = librosa.resample(  # type: ignore[union-attr]
            array, orig_sr=_SAMPLE_RATE, target_sr=_SPEAKER_SAMPLE_RATE
        )
    return (array * (0.95 / peak)).astype(np.float32)


def _prepare_16k(samples: Any, path: str | Path | None = None) -> Any | None:
    """Resampled, normalised 16 kHz waveform for the speaker encoder."""
    array = np.asarray(samples, dtype=np.float64).ravel()
    if array.size == 0:
        return None
    peak = float(np.max(np.abs(array)))
    if not np.isfinite(peak) or peak <= 1e-6:
        return None
    minimum = int(_MIN_EMBED_SECONDS * _SPEAKER_SAMPLE_RATE)
    preprocess = _preprocess_wav()
    if preprocess is not None:
        try:
            if path is not None:
                wav = preprocess(Path(path))
            else:
                wav = preprocess(
                    np.asarray(array, dtype=np.float32), source_sr=_SAMPLE_RATE
                )
            wav = np.asarray(wav, dtype=np.float32)
            if wav.size >= minimum:
                return wav
        except Exception:
            pass
    normalised = _normalise_16k(array)
    if normalised is None or normalised.size < minimum:
        return None
    return normalised


def _embed(samples: Any, path: str | Path | None = None) -> Any | None:
    """L2-normalised 256-dim speaker embedding, or None when unembeddable."""
    encoder = _voice_encoder()
    if encoder is None or samples is None:
        return None
    wav = _prepare_16k(samples, path)
    if wav is None:
        return None
    try:
        embedding = np.asarray(encoder.embed_utterance(wav), dtype=np.float64)
    except Exception:
        return None
    if embedding.size == 0 or not np.all(np.isfinite(embedding)):
        return None
    norm = float(np.linalg.norm(embedding))
    if not np.isfinite(norm) or norm <= 1e-12:
        return None
    return embedding / norm


def _feature(
    samples: Any, method: str, path: str | Path | None = None
) -> Any | None:
    """Method-appropriate feature vector for one clip (None when unusable)."""
    if method == METHOD_SPEAKER:
        return _embed(samples, path)
    if method == METHOD_MFCC:
        return _mfcc_vector(samples)
    return None


def _cosine_similarity(first: Any, second: Any) -> float:
    """Cosine similarity of two vectors, clipped into ``0.0..1.0``."""
    if first is None or second is None:
        return 0.0
    vector_a = np.asarray(first, dtype=np.float64).ravel()
    vector_b = np.asarray(second, dtype=np.float64).ravel()
    if vector_a.size != vector_b.size:
        return 0.0
    norm_a = float(np.linalg.norm(vector_a))
    norm_b = float(np.linalg.norm(vector_b))
    if norm_a <= 1e-12 and norm_b <= 1e-12:
        return 1.0
    if norm_a <= 1e-12 or norm_b <= 1e-12:
        return 0.0
    value = float(np.dot(vector_a, vector_b) / (norm_a * norm_b))
    if not np.isfinite(value):
        return 0.0
    return float(min(max(value, 0.0), 1.0))


# ---------------------------------------------------------------------------
# Public measurement API
# ---------------------------------------------------------------------------


def speaker_similarity(a: str | Path, b: str | Path) -> float:
    """Speaker similarity between two audio files, ``0.0..1.0``.

    ``1.0`` means "the same speaker"; the score is the cosine similarity of
    the two clips' :class:`resemblyzer.VoiceEncoder` embeddings. Anything
    that cannot be measured (missing/corrupt/silent file, or no measure
    available) scores the worst possible similarity, ``0.0``.
    """
    method = _active_method()
    if method == METHOD_UNAVAILABLE:
        return 0.0
    samples_a = _load_samples(a)
    samples_b = _load_samples(b)
    if samples_a is None or samples_b is None:
        return 0.0
    return _cosine_similarity(
        _feature(samples_a, method, a), _feature(samples_b, method, b)
    )


def timbre_distance(a: str | Path, b: str | Path) -> float:
    """Timbre distance between two audio files, ``0.0..1.0`` (``1.0`` = failed).

    Computed as ``1.0 - speaker_similarity(a, b)``: the name, the ``0..1``
    range and the "``0`` = identical" meaning are kept for existing callers,
    but the underlying measure is speaker similarity, not MFCC distance.
    """
    return float(min(max(1.0 - speaker_similarity(a, b), 0.0), 1.0))


def measure_drift(
    narration_path: str | Path,
    anchor_path: str | Path,
    threshold: float = DEFAULT_DRIFT_THRESHOLD,
    window_seconds: float = _WINDOW_SECONDS,
    hop_seconds: float = _HOP_SECONDS,
) -> DriftReport:
    """Worst speaker similarity of sliding narration windows against an anchor."""
    method = _active_method()
    if method == METHOD_UNAVAILABLE:
        return _unavailable_report(threshold, anchor_path=str(anchor_path))

    details: list[str] = []
    narration = _load_samples(narration_path)
    anchor_samples = _load_samples(anchor_path)
    if narration is None:
        details.append(f"narration-undecodable:{Path(narration_path).name}")
    if anchor_samples is None:
        details.append(f"anchor-undecodable:{Path(anchor_path).name}")
    if narration is None or anchor_samples is None:
        return _worst_report(threshold, str(anchor_path), method, details)

    anchor_feature = _feature(anchor_samples, method, anchor_path)
    if anchor_feature is None:
        details.append(f"anchor-unanalysable:{Path(anchor_path).name}")
        return _worst_report(threshold, str(anchor_path), method, details)

    window_samples = max(1, int(window_seconds * _SAMPLE_RATE))
    hop_samples = max(1, int(hop_seconds * _SAMPLE_RATE))
    similarities: list[float] = []
    if len(narration) < window_samples:
        details.append(f"narration-shorter-than-window:{len(narration)}")
        windows = [narration]
    else:
        windows = [
            narration[start : start + window_samples]
            for start in range(0, len(narration) - window_samples + 1, hop_samples)
        ]
        if not windows:
            windows = [narration]

    silent_windows = 0
    for index, window in enumerate(windows):
        rms = float(np.sqrt(np.mean(np.square(window)))) if window.size else 0.0
        if rms < _SILENCE_RMS:
            silent_windows += 1
            details.append(f"skipped-silent-window:{index}")
            continue
        feature = _feature(window, method)
        if feature is None:
            details.append(f"window-unanalysable:{index}")
            continue
        similarities.append(_cosine_similarity(feature, anchor_feature))

    if not similarities and silent_windows:
        details.append("all-windows-silent")
        feature = _feature(narration, method)
        if feature is not None:
            similarities.append(_cosine_similarity(feature, anchor_feature))

    if not similarities:
        return _worst_report(threshold, str(anchor_path), method, details)

    worst = min(similarities)
    mean = float(np.mean(similarities))
    return DriftReport(
        score=worst,
        max_distance=worst,
        mean_distance=mean,
        window_count=len(similarities),
        threshold=float(threshold),
        anchor_path=str(anchor_path),
        method=method,
        details=tuple(details),
    )


def measure_segment_drift(
    segment_paths: Sequence[str | Path],
    threshold: float = DEFAULT_DRIFT_THRESHOLD,
) -> DriftReport:
    """Worst speaker similarity between adjacent narration segments."""
    method = _active_method()
    if method == METHOD_UNAVAILABLE:
        return _unavailable_report(threshold)
    if len(segment_paths) < 2:
        return DriftReport(
            score=1.0,
            max_distance=1.0,
            mean_distance=1.0,
            window_count=0,
            threshold=float(threshold),
            method=method,
            details=("insufficient-segments-for-pairwise-drift",),
        )

    features = [
        _feature(_load_samples(path), method, path) for path in segment_paths
    ]
    similarities: list[float] = []
    details: list[str] = []
    for index in range(len(segment_paths) - 1):
        first, second = features[index], features[index + 1]
        if first is None or second is None:
            details.append(
                "segment-unanalysable:"
                f"{Path(segment_paths[index]).name}|"
                f"{Path(segment_paths[index + 1]).name}"
            )
            similarities.append(0.0)
            continue
        similarities.append(_cosine_similarity(first, second))

    worst = min(similarities)
    mean = float(np.mean(similarities))
    return DriftReport(
        score=worst,
        max_distance=worst,
        mean_distance=mean,
        window_count=len(similarities),
        threshold=float(threshold),
        method=method,
        details=tuple(details),
    )


def enforce_consistent_voice(
    segment_paths: Sequence[str | Path],
    anchor_path: str | Path | None = None,
    threshold: float = DEFAULT_DRIFT_THRESHOLD,
) -> DriftReport:
    """Combine segment-to-segment drift and anchor drift into one report.

    The score is the minimum of the two (the worst speaker similarity found),
    so a narration only passes when it is both internally consistent and
    consistent with the anchor. Never raises and never modifies the audio; the
    report only measures.
    """
    if _active_method() == METHOD_UNAVAILABLE:
        return _unavailable_report(threshold, anchor_path=str(anchor_path or ""))

    segment_report = measure_segment_drift(segment_paths, threshold=threshold)
    details = list(segment_report.details)
    pooled: list[float] = [segment_report.score, segment_report.mean_distance]
    window_count = segment_report.window_count
    used_anchor = ""
    if anchor_path is not None:
        for segment in segment_paths:
            anchor_report = measure_drift(segment, anchor_path, threshold=threshold)
            pooled.extend([anchor_report.score, anchor_report.mean_distance])
            details.extend(anchor_report.details)
        used_anchor = str(anchor_path)

    window_count = max(window_count, len(segment_paths))
    worst = min(pooled) if pooled else 1.0
    mean = float(np.mean(pooled)) if pooled else 1.0
    if worst <= 0.0:
        details.append("drift-at-minimum:check-audio-decode")
    return DriftReport(
        score=worst,
        max_distance=worst,
        mean_distance=mean,
        window_count=window_count,
        threshold=float(threshold),
        anchor_path=used_anchor,
        method=segment_report.method,
        details=tuple(details),
    )


# ---------------------------------------------------------------------------
# Anchor resolution
# ---------------------------------------------------------------------------


def _sibling_transcript(path: Path, fallback: str) -> str:
    """Read ``<anchor>.txt`` next to an anchor clip, else return ``fallback``.

    The transcript tells the provider what the reference clip says, which
    materially improves the voice lock, so a sibling transcript always wins
    over the (usually empty) caller-supplied text.
    """
    try:
        transcript = path.with_suffix(".txt")
        if transcript.is_file():
            text = transcript.read_text(encoding="utf-8", errors="replace").strip()
            if text:
                return text
    except OSError:
        pass
    return fallback


def resolve_voice_anchor(
    config_path: str | Path | None = None,
    provider: str = "",
    model: str = "",
    reference_text: str = "",
) -> VoiceAnchor | None:
    """Find a reference voice clip; None when no anchor exists anywhere."""
    candidates: list[Path] = []
    if config_path:
        candidates.append(Path(config_path))
    env_anchor = os.getenv(_ANCHOR_ENV_VAR, "").strip()
    if env_anchor:
        candidates.append(Path(env_anchor))
    candidates.extend(_REPO_ROOT / "assets" / "audio" / name for name in _ANCHOR_CANDIDATES)
    for candidate in candidates:
        try:
            if candidate.is_file():
                return VoiceAnchor(
                    audio_path=str(candidate),
                    reference_text=_sibling_transcript(candidate, reference_text),
                    provider=provider,
                    model=model,
                )
        except OSError:
            continue
    return None
