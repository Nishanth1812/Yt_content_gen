"""Spoken and visual clip selection for the ClipNova clips pipeline.

Task 2 of ``docs/superpowers/plans/2026-11-25-clips-pipeline.md``.

Two evidence paths feed the per-source clip quota in
:func:`select_clips`:

* :func:`transcribe_source` runs local faster-whisper (``CLIPNOVA_WHISPER_MODEL``,
  default ``small``) over the source audio when speech is present and returns
  a cached :class:`Transcript`. ASR failures raise :class:`TranscriptionError`
  and stay distinct from a completed empty transcript.
* Spoken excerpts go through the strict OpenRouter candidate ranker
  (``CLIPNOVA_RANK_MODEL``); provider calls stay on OpenRouter and never
  fall back. Visual highlights come from timed game audio peaks (reusing
  ClipNova's audio detector when present) and timed luma-motion bursts from
  FFmpeg-sampled frames.

All times that cross module boundaries are integer milliseconds.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

import numpy as np

from core.api_keys import openrouter_keys
from core.gemini_client import ProviderResponseError, _request_openrouter
from core.model_config import OPENROUTER_FALLBACK_MODEL_2
from pipeline.artifacts import atomic_write_json

if TYPE_CHECKING:  # Sources.py is not available in every checkout yet.
    from pipeline.clips.sources import SourceMedia


# Frozen contracts shared with the parallel renderer and runner.
@dataclass(frozen=True)
class Word:
    text: str
    start_ms: int
    end_ms: int
    confidence: float | None = None


@dataclass(frozen=True)
class Sentence:
    sentence_id: int
    words: tuple[Word, ...]


@dataclass(frozen=True)
class Transcript:
    video_id: str
    sha256: str
    duration_ms: int
    sentences: tuple[Sentence, ...]


@dataclass(frozen=True)
class ClipWindow:
    video_id: str
    mode: str
    start_ms: int
    end_ms: int
    rank: int
    reason: str
    evidence: tuple[int, ...] = ()


@dataclass(frozen=True)
class SelectionResult:
    windows: tuple[ClipWindow, ...]
    errors: tuple[str, ...] = ()


class TranscriptionError(RuntimeError):
    """ASR failed; retryable and distinct from a completed empty transcript."""


class _RankResponse(NamedTuple):
    reason: str
    scores: dict[str, int | float]
    start_ms: int
    end_ms: int
    first_sentence_id: int
    last_sentence_id: int


# Environment knobs.
_WHISPER_MODEL_ENV = "CLIPNOVA_WHISPER_MODEL"
_WHISPER_MODEL_DEFAULT = "small"
_RANK_MODEL_ENV = "CLIPNOVA_RANK_MODEL"

# Spoken excerpt bounds (seconds) required by the plan.
_SPOKEN_MIN_SECONDS = 20.0
_SPOKEN_MAX_SECONDS = 60.0
# Spoken ranker requests: four-minute chunks with 60 seconds of overlap.
_CHUNK_SECONDS = 240.0
_CHUNK_OVERLAP_SECONDS = 60.0
_RANK_MAX_OUTPUT_TOKENS = 1024
_RANK_TRANSIENT_STATUSES = frozenset({429, 502, 503, 504})

# Visual highlight bounds (seconds) and motion signal constants.
_VISUAL_MIN_SECONDS = 12.0
_VISUAL_MAX_SECONDS = 45.0
_VISUAL_WINDOW_MS = 24_000
_VISUAL_LEAD_MS = 8_000
_VISUAL_PEAK_BOOST = 1.25
_MOTION_INTERVAL_MS = 500  # fps=2 frame sampling
_MIN_MOTION_SCORE = 6.0
_MAD_MULTIPLIER = 3.0
_MIN_CONSECUTIVE_BURSTS = 2
_SENTENCE_PAUSE_MS = 500

# Whisper rows are (text, start_s, end_s, confidence) tuples; words split on
# a long pause (600 ms) become separate sentences.
_ASR_WORD_PAUSE_MS = 600


# ---------------------------------------------------------------------------
# Transcription


def transcribe_source(media: SourceMedia, work_dir: Path) -> Transcript:
    """Run local faster-whisper over the source audio and return a Transcript.

    Cached by media SHA-256 and the transcription settings. Sources without
    speech yield an empty transcript; ASR failures raise TranscriptionError.
    """
    model_size = os.getenv(_WHISPER_MODEL_ENV, "").strip() or _WHISPER_MODEL_DEFAULT
    if not media.has_audio:
        # Sources without speech get an empty transcript; nothing to cache.
        return Transcript(
            video_id=media.video_id,
            sha256=media.sha256,
            duration_ms=_media_duration_ms(media),
            sentences=(),
        )
    cache_path = _transcript_cache_path(media, model_size)
    cached = _load_transcript_cache(cache_path)
    if cached is not None:
        return cached

    duration_ms = _media_duration_ms(media)
    audio_path = _extract_mono_audio(media, work_dir)
    if audio_path is None:
        return Transcript(
            video_id=media.video_id,
            sha256=media.sha256,
            duration_ms=duration_ms,
            sentences=(),
        )

    try:
        rows, measured = _transcribe_words(audio_path, model_size)
    except TranscriptionError:
        raise
    except Exception as error:
        raise TranscriptionError(f"ASR failed on {audio_path}: {error}") from error
    sentences = _build_sentences(rows)
    transcript = Transcript(
        video_id=media.video_id,
        sha256=media.sha256,
        duration_ms=_transcript_duration_ms(media, measured),
        sentences=tuple(sentences),
    )
    _cache_transcript(cache_path, transcript)
    return transcript


def _media_duration_ms(media: SourceMedia) -> int:
    try:
        return int(round(float(media.duration_seconds) * 1000))
    except (TypeError, ValueError):
        return 0


def _transcript_duration_ms(media: SourceMedia, measured: float) -> int:
    try:
        measured_ms = int(round(float(measured) * 1000))
    except (TypeError, ValueError):
        measured_ms = 0
    return max(_media_duration_ms(media), measured_ms)


def _extract_mono_audio(media: SourceMedia, work_dir: Path) -> Path | None:
    """Extract mono audio with timestamps relative to the source video."""
    if not media.has_audio or not media.path or not Path(media.path).is_file():
        return None
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise TranscriptionError("ffmpeg not found on PATH")
    out_path = Path(work_dir) / "audio" / f"source_{media.sha256}.wav"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [
            ffmpeg,
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(media.path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "wav",
            str(out_path),
        ],
        capture_output=True,
        check=False,
    )
    if result.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        raise TranscriptionError(f"audio extraction failed: {message}")
    return out_path


def _transcribe_words(
    audio_path: Path, model_size: str
) -> tuple[list[tuple[str, float, float, float]], float]:
    """Run faster-whisper with word timestamps and automatic source language.

    No forced language: ``language=None`` lets Whisper detect the source
    language so multilingual pilots (for example Techno Gamerz with Hindi
    commentary) transcribe as heard. Beam 5 and VAD filtering are kept.
    """
    try:
        from faster_whisper import WhisperModel
    except Exception as error:
        raise TranscriptionError(f"faster-whisper unavailable: {error}") from error
    try:
        model = WhisperModel(model_size, device="cpu", compute_type="int8")
        segments, info = model.transcribe(
            str(audio_path),
            language=None,
            beam_size=5,
            word_timestamps=True,
            vad_filter=True,
        )
    except Exception as error:
        raise TranscriptionError(f"ASR failed on {audio_path}: {error}") from error

    rows: list[tuple[str, float, float, float]] = []
    for segment in segments:
        for word in getattr(segment, "words", None) or ():
            text = str(getattr(word, "word", "")).strip()
            if not text:
                continue
            try:
                start = float(word.start)
                end = float(word.end)
            except (AttributeError, TypeError, ValueError):
                continue
            if end < start:
                end = start
            try:
                probability = float(getattr(word, "probability", 1.0))
            except (TypeError, ValueError):
                probability = 1.0
            confidence = 0.0 if probability != probability else min(max(probability, 0.0), 1.0)
            rows.append((text, start, end, confidence))
    try:
        measured = float(getattr(info, "duration", 0.0) or 0.0)
    except (TypeError, ValueError):
        measured = 0.0
    return rows, max(measured, 0.0)


def _build_sentences(
    rows: list[tuple[str, float, float, float]],
) -> list[Sentence]:
    """Group ASR word rows into sentences on long silences."""
    sentences: list[Sentence] = []
    current: list[Word] = []

    def close() -> None:
        nonlocal current
        if current:
            sentences.append(Sentence(sentence_id=len(sentences), words=tuple(current)))
        current = []

    for text, start_s, end_s, confidence in rows:
        start_ms = max(int(round(start_s * 1000)), 0)
        end_ms = max(int(round(end_s * 1000)), start_ms)
        word = Word(text=text, start_ms=start_ms, end_ms=end_ms, confidence=confidence)
        if current and start_ms - current[-1].end_ms > _ASR_WORD_PAUSE_MS:
            close()
        current.append(word)
    close()
    return sentences


def _transcript_cache_path(media: SourceMedia, model_size: str) -> Path:
    return Path(tempfile.gettempdir()) / "clips_transcripts" / f"transcript_{media.sha256}_{model_size}.json"


def _load_transcript_cache(path: Path) -> Transcript | None:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("sentences"), list):
        return None
    sentences: list[Sentence] = []
    for item in payload["sentences"]:
        words = tuple(
            Word(text=w["text"], start_ms=int(w["start_ms"]), end_ms=int(w["end_ms"]), confidence=w.get("confidence"))
            for w in item.get("words", [])
            if isinstance(w, dict) and "text" in w
        )
        sentences.append(Sentence(sentence_id=int(item["sentence_id"]), words=words))
    try:
        duration_ms = int(payload.get("duration_ms", 0))
    except (TypeError, ValueError):
        duration_ms = 0
    return Transcript(
        video_id=str(payload.get("video_id", "")),
        sha256=str(payload.get("sha256", "")),
        duration_ms=duration_ms,
        sentences=tuple(sentences),
    )


def _cache_transcript(path: Path, transcript: Transcript) -> None:
    try:
        atomic_write_json(
            path,
            {
                "video_id": transcript.video_id,
                "sha256": transcript.sha256,
                "duration_ms": transcript.duration_ms,
                "sentences": [
                    {
                        "sentence_id": sentence.sentence_id,
                        "words": [
                            {"text": w.text, "start_ms": w.start_ms, "end_ms": w.end_ms, "confidence": w.confidence}
                            for w in sentence.words
                        ],
                    }
                    for sentence in transcript.sentences
                ],
            },
        )
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Visual highlights


def _sample_motion(media: SourceMedia, work_dir: Path) -> list[float] | None:
    """Sample 2 fps, 160px-wide grayscale frame pairs; return mean |luma diff|.

    Returns None when ffmpeg/ffprobe are unavailable or decoding fails.
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not media.path or not Path(media.path).is_file():
        return None
    width, height = 160, 90
    frames_path = Path(work_dir) / "visual_frames" / f"frames_{media.sha256}_{width}x{height}.gray"
    frames_path.parent.mkdir(parents=True, exist_ok=True)
    if not frames_path.is_file() or frames_path.stat().st_size == 0:
        temp_frames = frames_path.with_suffix(".gray.part")
        try:
            result = subprocess.run(
                [
                    ffmpeg, "-nostdin", "-loglevel", "error", "-y", "-i", str(media.path),
                    "-an", "-vf",
                    "fps=2,scale=160:90:force_original_aspect_ratio=decrease,pad=160:90:(ow-iw)/2:(oh-ih)/2",
                    "-f", "rawvideo", "-pix_fmt", "gray", str(temp_frames),
                ],
                capture_output=True,
                check=False,
            )
            if result.returncode != 0:
                return None
            os.replace(temp_frames, frames_path)
        finally:
            temp_frames.unlink(missing_ok=True)
    frame_count = frames_path.stat().st_size // (width * height)
    if frame_count < 2:
        return []
    frames = np.memmap(frames_path, dtype=np.uint8, mode="r", shape=(frame_count, height, width))
    return [
        float(np.abs(np.subtract(frames[index + 1], frames[index], dtype=np.int16)).mean())
        for index in range(frame_count - 1)
    ]


def _motion_threshold(motion: list[float]) -> float:
    values = np.asarray(motion, dtype=np.float64)
    median = float(np.median(values))
    mad = float(np.median(np.abs(values - median)))
    return max(_MIN_MOTION_SCORE, median + _MAD_MULTIPLIER * mad)


def _motion_bursts(motion: list[float], threshold: float) -> list[list[int]]:
    bursts: list[list[int]] = []
    current: list[int] = []
    for index, value in enumerate(motion):
        if value >= threshold:
            current.append(index)
        elif current:
            if len(current) >= _MIN_CONSECUTIVE_BURSTS:
                bursts.append(current)
            current = []
    if len(current) >= _MIN_CONSECUTIVE_BURSTS:
        bursts.append(current)
    return bursts


def _clipnova_peaks(media: SourceMedia) -> list[tuple[float, float]]:
    """Reuse ClipNova's audio peak detector as a motion-peak signal."""
    if not media.has_audio:
        return []
    try:
        from pipeline.clipnova.highlights import detect_highlights_from_audio

        windows = detect_highlights_from_audio(
            Path(media.path),
            media.video_id,
            min_duration=_VISUAL_MIN_SECONDS,
            max_duration=_VISUAL_MAX_SECONDS,
            max_highlights=10,
        )
        return [(float(w.start), float(w.end)) for w in windows]
    except Exception:
        return []


def _visual_candidates(
    media: SourceMedia,
    work_dir: Path,
    transcript: Transcript | None,
) -> tuple[list[ClipWindow], list[str]]:
    """Mine timed motion bursts as visual highlight candidates."""
    motion = _sample_motion(media, work_dir)
    if motion is None:
        return [], [f"visual motion analysis failed for {media.video_id}"]
    if not motion:
        return [], []
    threshold = _motion_threshold(motion)
    bursts = _motion_bursts(motion, threshold)
    if not bursts:
        return [], []
    duration_ms = _media_duration_ms(media)
    sentences = transcript.sentences if transcript is not None else ()
    clipnova_peaks = _clipnova_peaks(media)
    scored: list[tuple[ClipWindow, float]] = []
    for burst in bursts:
        peak_index = max(burst, key=lambda index: motion[index])
        peak_time_ms = int((peak_index + 0.5) * _MOTION_INTERVAL_MS)
        window_ms = _expand_to_sentence_edges(
            (max(0, peak_time_ms - _VISUAL_LEAD_MS), peak_time_ms - _VISUAL_LEAD_MS + _VISUAL_WINDOW_MS),
            sentences,
            duration_ms,
        )
        if window_ms is None:
            continue
        duration_s = (window_ms[1] - window_ms[0]) / 1000.0
        if not (_VISUAL_MIN_SECONDS <= duration_s <= _VISUAL_MAX_SECONDS):
            continue
        score = motion[peak_index]
        boosted = any(
            start - 1.0 <= peak_time_ms / 1000.0 <= end + 1.0
            for start, end in clipnova_peaks
        )
        if boosted:
            score *= _VISUAL_PEAK_BOOST
        window = ClipWindow(
            video_id=media.video_id,
            mode="visual",
            start_ms=window_ms[0],
            end_ms=window_ms[1],
            rank=0,
            reason=f"motion peak {score:.1f}",
            evidence=(peak_time_ms,),
        )
        scored.append((window, score))
        print(
            f"      [clips:visual] {media.video_id} motion peak={score:.1f} "
            f"at {peak_time_ms / 1000.0:.1f}s window={window_ms[0] / 1000.0:.1f}.."
            f"{window_ms[1] / 1000.0:.1f}s"
        )
    scored.sort(key=lambda item: (-item[1], item[0].start_ms, item[0].end_ms))
    windows = _dedupe_intervals([window for window, _ in scored])
    print(
        f"      [clips:visual] {media.video_id} threshold={threshold:.1f} "
        f"bursts={len(bursts)} windows={len(windows)}"
    )
    return windows, []


def _expand_to_sentence_edges(
    window_ms: tuple[int, int],
    sentences: tuple[Sentence, ...],
    duration_ms: int,
) -> tuple[int, int] | None:
    """Expand a window edge that lands inside a sentence to the sentence edge."""
    start_ms, end_ms = window_ms
    for sentence in sentences:
        words = sentence.words
        sent_start = words[0].start_ms if words else 0
        sent_end = words[-1].end_ms if words else 0
        if sent_start < start_ms < sent_end:
            start_ms = sent_start
        if sent_start < end_ms < sent_end:
            end_ms = sent_end
    start_ms = max(0, min(start_ms, duration_ms))
    end_ms = max(0, min(end_ms, duration_ms))
    if end_ms <= start_ms:
        return None
    if end_ms - start_ms > _VISUAL_MAX_SECONDS * 1000:
        return None
    if end_ms - start_ms < _VISUAL_MIN_SECONDS * 1000:
        end_ms = min(start_ms + int(_VISUAL_MIN_SECONDS * 1000), duration_ms)
        if end_ms - start_ms < _VISUAL_MIN_SECONDS * 1000:
            return None
    return start_ms, end_ms


# ---------------------------------------------------------------------------
# Spoken excerpts via the OpenRouter candidate ranker


def _chunk_bounds(duration_ms: int) -> list[tuple[int, int]]:
    """Four-minute transcript chunks with 60 seconds of overlap."""
    if duration_ms <= 0:
        return []
    chunk_ms = int(_CHUNK_SECONDS * 1000)
    overlap_ms = int(_CHUNK_OVERLAP_SECONDS * 1000)
    step = chunk_ms - overlap_ms
    bounds: list[tuple[int, int]] = []
    start = 0
    while start < duration_ms:
        end = min(start + chunk_ms, duration_ms)
        bounds.append((start, end))
        if end >= duration_ms:
            break
        start += step
    return bounds


def _build_rank_prompt(transcript: Transcript, chunk_start_ms: int, chunk_end_ms: int) -> str:
    lines = [
        "Rank short quoted passages from a video transcript.",
        f"Video: {transcript.video_id}; total {transcript.duration_ms} ms.",
        f"Analyze the passage covering {chunk_start_ms}..{chunk_end_ms} ms.",
        'Return ONE JSON object only (no other text) with keys: "reason",',
        '"scores" {"opening": 1-5, "standalone": 1-5, "payoff": 1-5} (all >= 3),',
        '"start_sentence_id" and "end_sentence_id" (required). Sentence IDs are',
        "the first and last sentence of the selected passage.",
        'Return {"no_candidate": true} if no 20–60 second passage is self-contained.',
        "Sentences (ID followed by text):",
    ]
    for sentence in _chunk_sentences(transcript, chunk_start_ms, chunk_end_ms):
        text = " ".join(word.text for word in sentence.words)
        lines.append(f"  [{sentence.sentence_id}] {text}")
    lines.append(f"Chunk bounds: {chunk_start_ms}..{chunk_end_ms} ms")
    return "\n".join(lines)


def _chunk_sentences(transcript: Transcript, start_ms: int, end_ms: int) -> list[Sentence]:
    return [
        sentence for sentence in transcript.sentences
        if sentence.words and start_ms <= sentence.words[0].start_ms
        and sentence.words[-1].end_ms <= end_ms
    ]


def _ranker_model() -> str:
    """Use a ClipNova override or the repository's Nemotron OpenRouter model."""
    return os.getenv(_RANK_MODEL_ENV, "").strip() or OPENROUTER_FALLBACK_MODEL_2


def _request_rank_with_retry(api_key: str, prompt: str, model: str) -> str:
    """One transient retry on transient provider statuses; timeout is finite."""
    for attempt in (1, 2):
        try:
            return _request_openrouter(
                api_key,
                prompt,
                model=model,
                max_output_tokens=_RANK_MAX_OUTPUT_TOKENS,
            )
        except ProviderResponseError as error:
            if attempt == 2 or error.status_code not in _RANK_TRANSIENT_STATUSES:
                raise
        except Exception:
            if attempt == 2:
                raise
    raise RuntimeError("unreachable")  # pragma: no cover


def _rank_with_keys(prompt: str, model: str) -> str:
    """Try each configured OpenRouter key once; never another provider."""
    ring = openrouter_keys()
    if not ring.has_keys:
        raise RuntimeError("OPENROUTER_API_KEY is not configured; the clips ranker requires OpenRouter")
    errors: list[str] = []
    for _ in range(max(ring.count, 1)):
        key = ring.current()
        if key:
            try:
                return _request_rank_with_retry(key, prompt, model)
            except Exception as error:
                errors.append(str(error))
                ring.rotate()
    raise RuntimeError(f"OpenRouter ranker unavailable: {'; '.join(errors)}")


def _parse_rank_response(text: str, transcript: Transcript) -> _RankResponse | None:
    """Strictly validate the ranker JSON and resolve bounds locally.

    First/last sentence IDs must exist, be ordered, and the locally resolved
    span must be 20–60 seconds.
    """
    try:
        data = json.loads(str(text).strip())
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    reason_raw = data.get("reason")
    if not isinstance(reason_raw, str) or not reason_raw.strip():
        return None
    reason = reason_raw.strip()
    scores_raw = data.get("scores")
    if not isinstance(scores_raw, dict):
        return None
    scores: dict[str, int | float] = {}
    for key in ("opening", "standalone", "payoff"):
        value = scores_raw.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if not 1 <= value <= 5:
            return None
        scores[key] = value
    if min(scores.values()) < 3:
        return None
    first_id = data.get("start_sentence_id")
    last_id = data.get("end_sentence_id")
    if isinstance(first_id, bool) or isinstance(last_id, bool):
        return None
    if not isinstance(first_id, int) or not isinstance(last_id, int):
        return None
    sentence_count = len(transcript.sentences)
    if not (0 <= first_id < sentence_count and 0 <= last_id < sentence_count):
        return None
    if first_id > last_id:
        return None
    start_words = transcript.sentences[first_id].words
    last_words = transcript.sentences[last_id].words
    if not start_words or not last_words:
        return None
    start_ms = start_words[0].start_ms
    end_ms = last_words[-1].end_ms
    if end_ms - start_ms < _SPOKEN_MIN_SECONDS * 1000 or end_ms - start_ms > _SPOKEN_MAX_SECONDS * 1000:
        return None
    return _RankResponse(
        reason=reason,
        scores=scores,
        start_ms=start_ms,
        end_ms=end_ms,
        first_sentence_id=first_id,
        last_sentence_id=last_id,
    )


def _spoken_candidates(
    media: SourceMedia,
    transcript: Transcript,
    work_dir: Path,
    max_clips: int,
) -> tuple[list[ClipWindow], list[str]]:
    """Rank spoken excerpts through the OpenRouter candidate ranker."""
    candidates: list[tuple[ClipWindow, float]] = []
    errors: list[str] = []
    try:
        model = _ranker_model()
    except Exception as error:
        return [], [f"spoken ranker unavailable for {media.video_id}: {error}"]
    consecutive_errors = 0
    for chunk_start_ms, chunk_end_ms in _chunk_bounds(transcript.duration_ms):
        if not _chunk_sentences(transcript, chunk_start_ms, chunk_end_ms):
            continue
        try:
            text = _rank_with_keys(_build_rank_prompt(transcript, chunk_start_ms, chunk_end_ms), model)
        except Exception as error:
            errors.append(f"spoken ranker failed for {media.video_id} chunk {chunk_start_ms}..{chunk_end_ms} ms: {error}")
            consecutive_errors += 1
            if consecutive_errors >= 3:
                errors.append(f"stopped spoken ranking after consecutive provider errors for {media.video_id}")
                break
            continue
        consecutive_errors = 0
        parsed = _parse_rank_response(text, transcript)
        if parsed is None:
            continue
        if parsed.start_ms < chunk_start_ms or parsed.end_ms > chunk_end_ms:
            errors.append(f"spoken ranker returned a passage outside its chunk for {media.video_id}")
            continue
        window = ClipWindow(
            video_id=media.video_id,
            mode="spoken",
            start_ms=parsed.start_ms,
            end_ms=parsed.end_ms,
            rank=0,
            reason=(
                f"opening={parsed.scores['opening']} standalone={parsed.scores['standalone']} "
                f"payoff={parsed.scores['payoff']}: {parsed.reason}"
            ),
            evidence=(parsed.first_sentence_id, parsed.last_sentence_id),
        )
        score_sum = sum(float(value) for value in parsed.scores.values())
        candidates.append((window, score_sum))
    # Rank by score sum, then earlier start and end.
    candidates.sort(key=lambda item: (-item[1], item[0].start_ms, item[0].end_ms))
    windows = _dedupe_spoken([window for window, _ in candidates], transcript)
    return windows[:max_clips], errors


# ---------------------------------------------------------------------------
# Merge and selection entry points


def _with_rank(window: ClipWindow, rank: int) -> ClipWindow:
    return replace(window, rank=rank)


def _alternate(first: list[ClipWindow], second: list[ClipWindow]) -> list[ClipWindow]:
    merged: list[ClipWindow] = []
    for index in range(max(len(first), len(second))):
        if index < len(first):
            merged.append(first[index])
        if index < len(second):
            merged.append(second[index])
    return merged


def _duration_s(window: ClipWindow) -> float:
    return max(0, window.end_ms - window.start_ms) / 1000.0


def _time_overlap_covers(a: ClipWindow, b: ClipWindow) -> bool:
    """Overlap of at least 70% of the shorter interval."""
    overlap = min(a.end_ms, b.end_ms) - max(a.start_ms, b.start_ms)
    if overlap <= 0:
        return False
    shorter = min(_duration_s(a), _duration_s(b))
    return shorter > 0 and overlap / shorter >= 0.7


def _window_words(transcript: Transcript, start_ms: int, end_ms: int) -> list[Word]:
    words: list[Word] = []
    for sentence in transcript.sentences:
        for word in sentence.words:
            if word.start_ms >= start_ms and word.end_ms <= end_ms:
                words.append(word)
    return words


def _shared_word_coverage(transcript: Transcript, a: ClipWindow, b: ClipWindow) -> float:
    """Longest contiguous shared word sequence as a share of the shorter window."""
    words_a = _window_words(transcript, a.start_ms, a.end_ms)
    words_b = _window_words(transcript, b.start_ms, b.end_ms)
    if not words_a or not words_b:
        return 0.0
    texts_a = [word.text for word in words_a]
    texts_b = [word.text for word in words_b]
    best = 0
    for start_a in range(len(texts_a)):
        for start_b in range(len(texts_b)):
            length = 0
            while (
                start_a + length < len(texts_a)
                and start_b + length < len(texts_b)
                and texts_a[start_a + length] == texts_b[start_b + length]
            ):
                length += 1
            best = max(best, length)
    return best / min(len(texts_a), len(texts_b))


def _dedupe_spoken(windows: list[ClipWindow], transcript: Transcript) -> list[ClipWindow]:
    kept: list[ClipWindow] = []
    for window in windows:
        if any(
            _time_overlap_covers(window, other)
            or _shared_word_coverage(transcript, window, other) >= 0.5
            for other in kept
        ):
            continue
        kept.append(window)
    return kept


def _dedupe_intervals(windows: list[ClipWindow]) -> list[ClipWindow]:
    kept: list[ClipWindow] = []
    for window in windows:
        if any(_time_overlap_covers(window, other) for other in kept):
            continue
        kept.append(window)
    return kept


def _merge(
    media: SourceMedia,
    spoken: list[ClipWindow],
    visual: list[ClipWindow],
    max_clips: int,
) -> list[ClipWindow]:
    """Alternate ranked lists (visual first on gaming), drop duplicates.

    A lower-priority candidate whose overlap covers at least 70% of the
    shorter interval with an accepted one is dropped. Remaining slots are
    then filled from either list.
    """
    gaming = media.kind == "gaming"
    first, second = (visual, spoken) if gaming else (spoken, visual)
    merged: list[ClipWindow] = []
    for window in _alternate(first, second):
        if any(_time_overlap_covers(window, other) for other in merged):
            continue
        merged.append(window)
    for window in first + second:
        if len(merged) >= max_clips:
            break
        if window not in merged and not any(
            _time_overlap_covers(window, other) for other in merged
        ):
            merged.append(window)
    return [_with_rank(window, index + 1) for index, window in enumerate(merged[:max_clips])]


def select_clips(
    media: SourceMedia,
    transcript: Transcript | None,
    max_clips: int = 3,
    work_dir: Path | None = None,
) -> SelectionResult:
    """Select up to ``max_clips`` windows for one source.

    Runs the visual path for every source and the spoken path when a
    transcript exists. With no transcript after ASR failure, spoken selection
    is skipped and visual candidates are retained; that failure is recorded
    in ``SelectionResult.errors``.
    """
    if work_dir is None:
        work_dir = Path(tempfile.mkdtemp(prefix="clips-select-"))
    errors: list[str] = []
    visual, visual_errors = _visual_candidates(media, work_dir, transcript)
    errors.extend(visual_errors)
    spoken: list[ClipWindow] = []
    if transcript is None:
        errors.append(
            f"transcript missing after transcription failure for {media.video_id}; "
            "spoken selection skipped, visual candidates retained"
        )
    elif transcript.sentences:
        spoken, spoken_errors = _spoken_candidates(media, transcript, work_dir, max_clips)
        errors.extend(spoken_errors)
    return SelectionResult(windows=tuple(_merge(media, spoken, visual, max_clips)), errors=tuple(errors))
