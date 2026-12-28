"""Word-level forced alignment of narration audio against the written script.

Real word timestamps come from faster-whisper running over the actual
narration audio. When STT is unavailable (not installed, model download
fails, missing audio) a deterministic proportional fallback distributes the
script words across the measured audio duration so downstream caption
stages keep working; the caller can detect that path via
``WordAlignment.method == "segment-fallback"``.
"""

from __future__ import annotations

import hashlib
import json
import re
import wave
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Mapping, Sequence

try:
    from pipeline.artifacts import atomic_write_json
except ImportError:  # pragma: no cover - artifacts always ships with the repo
    atomic_write_json = None


_WORD_RE = re.compile(r"[\w'’-]+", re.UNICODE)
_MATCH_THRESHOLD = 0.6
_NOMINAL_CHARS_PER_SECOND = 12.5
_AV_TIME_BASE = 1_000_000


def tokenize_words(text: str) -> list[str]:
    """Extract lowercase word tokens, dropping punctuation and spacing.

    Surrounding quotation marks are punctuation, not part of the spoken word:
    ``'spy'`` in a script must align to the heard token ``spy``. Internal
    apostrophes (contractions and possessives such as ``Sweden's``) are kept.
    """
    source = "" if text is None else str(text)
    tokens: list[str] = []
    for match in _WORD_RE.finditer(source):
        token = match.group(0).strip("'’\"").casefold()
        if token:
            tokens.append(token)
    return tokens


@dataclass(frozen=True)
class AlignedWord:
    text: str
    start: float
    end: float
    confidence: float = 1.0


@dataclass(frozen=True)
class WordAlignment:
    words: tuple[AlignedWord, ...]
    script_ratio: float
    method: str
    audio_duration: float

    @property
    def timing_provenance(self) -> str:
        return "measured" if self.method == "faster-whisper" and self.words else "estimated"

    def to_dict(self) -> dict[str, Any]:
        return {
            "words": [
                {
                    "text": word.text,
                    "start": word.start,
                    "end": word.end,
                    "confidence": word.confidence,
                }
                for word in self.words
            ],
            "script_ratio": self.script_ratio,
            "method": self.method,
            "timing_provenance": self.timing_provenance,
            "audio_duration": self.audio_duration,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any] | None) -> "WordAlignment":
        if not isinstance(payload, Mapping):
            payload = {}
        words: list[AlignedWord] = []
        for item in payload.get("words", ()) or ():
            if not isinstance(item, Mapping):
                continue
            text = str(item.get("text", "")).strip()
            if not text:
                continue
            try:
                start = float(item.get("start", 0.0))
                end = float(item.get("end", 0.0))
                confidence = float(item.get("confidence", 1.0))
            except (TypeError, ValueError):
                continue
            words.append(
                AlignedWord(
                    text=text,
                    start=start,
                    end=max(end, start),
                    confidence=min(max(confidence, 0.0), 1.0),
                )
            )
        try:
            ratio = float(payload.get("script_ratio", 0.0))
        except (TypeError, ValueError):
            ratio = 0.0
        try:
            duration = float(payload.get("audio_duration", 0.0))
        except (TypeError, ValueError):
            duration = 0.0
        return cls(
            words=tuple(words),
            script_ratio=min(max(ratio, 0.0), 1.0),
            method=str(payload.get("method", "segment-fallback")),
            audio_duration=max(duration, 0.0),
        )

    def words_between(self, start: float, end: float) -> tuple[AlignedWord, ...]:
        """Return every word whose span overlaps the [start, end] window."""
        low, high = sorted((float(start), float(end)))
        return tuple(
            word for word in self.words if word.end > low and word.start < high
        )

    def spans_for(self, texts: Sequence[str]) -> tuple[tuple[float, float], ...]:
        """Map segment texts onto contiguous runs of the aligned word stream.

        Each segment is matched by walking the aligned words and accepting
        the first window of matching length whose token similarity reaches
        ``_MATCH_THRESHOLD``. Unmatched segments fall back to an equal share
        of the unclaimed timeline between their neighbours and never raise.
        """
        token_lists = [tokenize_words(text) for text in texts]
        folded = [word.text.casefold() for word in self.words]
        matches: list[tuple[float, float, int] | None] = []
        pointer = 0
        for tokens in token_lists:
            match = self._match_run(tokens, pointer, folded)
            matches.append(match)
            if match is not None:
                pointer = match[2]

        spans: list[tuple[float, float]] = []
        cursor = 0.0
        index = 0
        while index < len(token_lists):
            if matches[index] is not None:
                cursor = matches[index][1]
                spans.append((matches[index][0], matches[index][1]))
                index += 1
                continue
            run = 0
            scan = index
            while scan < len(token_lists) and matches[scan] is None:
                run += 1
                scan += 1
            right = matches[scan][0] if scan < len(token_lists) else self.audio_duration
            share = max(0.0, float(right) - cursor) / run
            for _ in range(run):
                end = cursor + share
                spans.append((round(cursor, 3), max(round(end, 3), round(cursor, 3))))
                cursor = end
            index = scan
        return tuple(spans)

    def _match_run(
        self,
        tokens: Sequence[str],
        pointer: int,
        folded: Sequence[str],
    ) -> tuple[float, float, int] | None:
        """Find the first aligned-word run matching ``tokens`` with tolerance."""
        if not tokens or pointer >= len(folded):
            return None
        target = len(tokens)
        tokens_tuple = tuple(tokens)
        best_score, best_size, best_start = 0.0, 0, pointer
        for size in (target, target - 1, target + 1):
            if size < 1:
                continue
            for start in range(pointer, len(folded) - size + 1):
                window = tuple(folded[start : start + size])
                score = SequenceMatcher(None, tokens_tuple, window, autojunk=False).ratio()
                if score > best_score:
                    best_score, best_size, best_start = score, size, start
                    if score >= 1.0:
                        break
            if best_score >= 1.0:
                break
        if best_score < _MATCH_THRESHOLD:
            return None
        return (
            self.words[best_start].start,
            self.words[best_start + best_size - 1].end,
            best_start + best_size,
        )


def align_narration(
    audio_path: str | Path,
    script: str,
    cache_dir: str | Path | None = None,
    model_size: str = "tiny.en",
) -> WordAlignment:
    """Align ``script`` to narration audio with real word-level timestamps.

    Runs faster-whisper on the actual audio. Any failure (not installed,
    model download failed, unreadable audio) returns a deterministic
    segment-fallback alignment instead of raising.
    """
    audio = Path(audio_path)
    script_tokens = tokenize_words(script)

    if not audio.is_file():
        return _fallback_alignment(script_tokens, _fallback_duration(audio, script_tokens))

    cache_file = _alignment_cache_file(audio, cache_dir)
    if cache_file is not None:
        cached = _load_alignment_cache(cache_file)
        if cached is not None:
            alignment = WordAlignment.from_dict(cached)
            if alignment.timing_provenance == "measured":
                return alignment

    try:
        heard, measured = _transcribe_words(audio, model_size)
        duration = _resolve_duration(audio, measured)
    except Exception:
        return _cache_alignment(
            _fallback_alignment(script_tokens, _fallback_duration(audio, script_tokens)),
            cache_file,
        )

    word_rows = _normalise_heard_rows(heard)
    if not word_rows:
        return _cache_alignment(
            _fallback_alignment(script_tokens, max(duration, _estimate_duration(script_tokens))),
            cache_file,
        )

    words = tuple(
        AlignedWord(text=row[0], start=row[1], end=row[2], confidence=row[3])
        for row in word_rows
    )
    audio_duration = max(duration, words[-1].end, 0.0)
    heard_tokens = [token for row in word_rows for token in tokenize_words(row[0])]
    ratio = SequenceMatcher(None, tuple(script_tokens), tuple(heard_tokens), autojunk=False).ratio()
    alignment = WordAlignment(
        words=words,
        script_ratio=min(max(ratio, 0.0), 1.0),
        method="faster-whisper",
        audio_duration=round(audio_duration, 3),
    )
    return _cache_alignment(alignment, cache_file)


def align_from_timeline(
    timeline_segments: Sequence[Any],
    script: str,
    audio_duration: float,
) -> WordAlignment:
    """Build a no-STT alignment inside measured timeline segments.

    ``timeline_segments`` yields ``(segment, text)`` pairs where ``segment``
    is a :class:`pipeline.audio.timeline.TimedNarrationSegment` (or anything
    with ``start``/``end``); segment mappings with ``start``/``end`` keys and
    a separate parallel ``text`` also work. Words are distributed inside each
    measured segment proportionally to word length. ``script`` is accepted
    for API symmetry; with no heard words the ratio is 0.0 by definition.
    """
    duration = max(0.0, float(audio_duration))
    words: list[AlignedWord] = []
    for item in timeline_segments:
        start, end, text = _segment_bounds(item, duration)
        tokens = [match.group(0) for match in _WORD_RE.finditer(text)]
        for token, word_start, word_end in _spread_words(tokens, start, end):
            words.append(AlignedWord(text=token, start=word_start, end=word_end))
    return WordAlignment(
        words=tuple(words),
        script_ratio=0.0,
        method="segment-fallback",
        audio_duration=duration,
    )


def _transcribe_words(
    audio_path: Path, model_size: str
) -> tuple[list[tuple[str, float, float, float]], float]:
    """Run faster-whisper and return per-token (text, start, end, confidence).

    Deferred import keeps module import cheap and offline. The transcription
    call carries ``word_timestamps=True, vad_filter=True, beam_size=5`` with
    English forced; multi-word whisper tokens are split evenly across their
    recorded span so the word stream stays one token per entry.
    """
    from faster_whisper import WhisperModel

    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    segments, info = model.transcribe(
        str(audio_path),
        language="en",
        beam_size=5,
        word_timestamps=True,
        vad_filter=True,
    )
    rows: list[tuple[str, float, float, float]] = []
    for segment in segments:
        for word in getattr(segment, "words", None) or ():
            text = str(getattr(word, "word", "")).strip()
            try:
                start = float(word.start)
                end = float(word.end)
            except (AttributeError, TypeError, ValueError):
                continue
            try:
                probability = float(getattr(word, "probability", 1.0))
            except (TypeError, ValueError):
                probability = 1.0
            if probability != probability or probability < 0.0:
                probability = 1.0
            tokens = [match.group(0) for match in _WORD_RE.finditer(text)]
            if not tokens:
                continue
            step = max(0.0, end - start) / len(tokens)
            for index, token in enumerate(tokens):
                token_start = round(start + index * step, 3)
                token_end = max(round(start + (index + 1) * step, 3), token_start)
                rows.append((token, token_start, token_end, min(probability, 1.0)))
    try:
        measured = float(getattr(info, "duration", 0.0) or 0.0)
    except (TypeError, ValueError):
        measured = 0.0
    return rows, measured


def _normalise_heard_rows(
    heard: Sequence[Any],
) -> list[tuple[str, float, float, float]]:
    rows: list[tuple[str, float, float, float]] = []
    for row in heard or ():
        try:
            text = str(row[0]).strip()
            start = round(float(row[1]), 3)
            end = round(float(row[2]), 3)
        except (IndexError, TypeError, ValueError):
            continue
        if not text or start < 0.0:
            continue
        confidence = 1.0
        if len(row) > 3 and row[3] is not None:
            try:
                confidence = float(row[3])
            except (TypeError, ValueError):
                confidence = 1.0
        rows.append(
            (text, start, max(end, start), min(max(confidence, 0.0), 1.0))
        )
    return rows


def _resolve_duration(audio: Path, measured: Any) -> float:
    try:
        duration = float(measured)
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0.0:
        try:
            duration = _measure_duration(audio)
        except Exception:
            duration = 0.0
    return max(0.0, duration)


def _measure_duration(path: Path) -> float:
    """Measure media duration without depending on ffmpeg being on PATH."""
    try:
        import av

        with av.open(str(path)) as container:
            duration = float(container.duration or 0) / _AV_TIME_BASE
            if duration > 0.0:
                return duration
    except Exception:
        pass
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb") as source:
                frame_rate = source.getframerate()
                if frame_rate > 0:
                    return source.getnframes() / float(frame_rate)
        except (wave.Error, EOFError, OSError):
            pass
    try:
        from pydub import AudioSegment

        return len(AudioSegment.from_file(path)) / 1000.0
    except Exception as error:
        raise ValueError(f"Could not measure audio duration: {path}") from error


def _fallback_duration(audio: Path, tokens: Sequence[str]) -> float:
    """Duration for the fallback: measured, or a nominal reading-rate estimate."""
    try:
        measured = _measure_duration(audio)
        if measured > 0.0:
            return measured
    except Exception:
        pass
    return _estimate_duration(tokens)


def _estimate_duration(tokens: Sequence[str]) -> float:
    """Estimate narration length at a nominal 12.5 characters per second."""
    weight = sum(max(1, len(token)) for token in tokens)
    return max(1.0, round(weight / _NOMINAL_CHARS_PER_SECOND, 3))


def _fallback_alignment(tokens: Sequence[str], duration: float) -> WordAlignment:
    words = tuple(
        AlignedWord(text=token, start=start, end=end)
        for token, start, end in _spread_words(list(tokens), 0.0, max(0.0, float(duration)))
    )
    return WordAlignment(
        words=words,
        script_ratio=0.0,
        method="segment-fallback",
        audio_duration=round(max(0.0, float(duration)), 3),
    )


def _spread_words(
    tokens: Sequence[str], start: float, end: float
) -> list[tuple[str, float, float]]:
    """Spread tokens proportionally to word length across [start, end].

    Longer words get proportionally more time, which mirrors measured TTS
    pacing closely enough for caption grouping when no real timestamps exist.
    """
    span = max(0.0, float(end) - max(0.0, float(start)))
    origin = max(0.0, float(start))
    if not tokens:
        return []
    weights = [max(1, len(token)) for token in tokens]
    total = float(sum(weights))
    if span <= 0.0:
        return [(token, round(origin, 3), round(origin, 3)) for token in tokens]
    cursor = origin
    rows: list[tuple[str, float, float]] = []
    for token, weight in zip(tokens, weights):
        share = span * (weight / total)
        word_start = round(min(cursor, origin + span), 3)
        word_end = round(min(cursor + share, origin + span), 3)
        rows.append((token, word_start, max(word_end, word_start)))
        cursor += share
    return rows


def _segment_bounds(item: Any, duration: float) -> tuple[float, float, str]:
    if isinstance(item, (tuple, list)) and len(item) == 2:
        segment, text = item
    else:
        segment, text = item, ""
    text = "" if text is None else str(text)
    if isinstance(segment, Mapping):
        raw_start = segment.get("start", 0.0)
        raw_end = segment.get("end", 0.0)
    else:
        raw_start = getattr(segment, "start", 0.0)
        raw_end = getattr(segment, "end", 0.0)
    try:
        start = min(max(float(raw_start), 0.0), duration)
        end = min(max(float(raw_end), 0.0), duration)
    except (TypeError, ValueError):
        return 0.0, 0.0, text
    return start, max(end, start), text


def _alignment_cache_file(audio: Path, cache_dir: str | Path | None) -> Path | None:
    if cache_dir is None:
        return None
    digest = hashlib.sha256(audio.read_bytes()).hexdigest()
    return Path(cache_dir) / f"alignment_{digest}.json"


def _load_alignment_cache(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, Mapping) or not isinstance(payload.get("words"), list):
        return None
    return payload


def _cache_alignment(
    alignment: WordAlignment, cache_file: Path | None
) -> WordAlignment:
    if cache_file is None:
        return alignment
    payload = alignment.to_dict()
    try:
        if atomic_write_json is not None:
            atomic_write_json(cache_file, payload)
        else:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
    except OSError:
        pass
    return alignment
