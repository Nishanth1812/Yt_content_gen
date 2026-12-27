"""Word-timed verbatim speech transcription for short-form captions."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import requests
from core.subprocess_runner import run_checked


_END_PUNCTUATION = re.compile(r"[.!?][\"'’)]*$")
_TOKEN = re.compile(r"[\w’'-]+", re.UNICODE)
_ENDPOINT = (
    "https://1598d209-5e27-4d3c-8079-4751568b1081.invocation.api.nvcf.nvidia.com"
    "/v1/audio/transcriptions"
)


def _normalized_words(items: list[Any]) -> list[dict[str, Any]]:
    """Convert Parakeet word offsets (milliseconds) to the caption word shape."""
    words: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        text = str(item.get("word") or item.get("text") or "").strip()
        try:
            start, end = float(item["start"]) / 1000.0, float(item["end"]) / 1000.0
        except (KeyError, TypeError, ValueError):
            continue
        if text and end > start >= 0:
            words.append({"type": "word", "text": text, "start": start, "end": end})
    return words


def transcribe_audio(audio_path: str | Path, cache_dir: str | Path) -> dict[str, Any]:
    """Call NVIDIA Parakeet with word offsets and cache by audio contents."""
    audio = Path(audio_path)
    if not audio.is_file():
        raise FileNotFoundError(f"Narration audio does not exist: {audio}")
    api_key = os.getenv("NVIDIA_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("NVIDIA_API_KEY is required for word-timed captions")

    digest = hashlib.sha256(audio.read_bytes()).hexdigest()
    cache_file = Path(cache_dir) / f"{digest}.json"
    if cache_file.is_file():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(cached.get("words"), list):
                return cached
        except (OSError, TypeError, json.JSONDecodeError):
            pass

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg is required to prepare audio for NVIDIA Parakeet")
    with tempfile.TemporaryDirectory(prefix="parakeet_asr_") as work:
        prepared_audio = Path(work) / "audio.wav"
        run_checked(
            [ffmpeg, "-y", "-v", "error", "-i", str(audio), "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(prepared_audio)],
            timeout_s=300, label="prepare transcription audio",
        )
        with prepared_audio.open("rb") as handle:
            response = requests.post(
                _ENDPOINT,
                headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
                files={"file": (prepared_audio.name, handle, "audio/wav")},
                data={"language": "en-US", "word_time_offsets": "true"},
                timeout=1800,
            )
    if response.status_code != 200:
        raise RuntimeError(f"Parakeet returned HTTP {response.status_code}")
    result = response.json()
    if not isinstance(result, dict) or not isinstance(result.get("words"), list):
        raise RuntimeError("Parakeet response did not contain word timestamps")
    transcript = {
        "text": str(result.get("text") or "").strip(),
        "words": _normalized_words(result["words"]),
    }
    if not transcript["words"]:
        raise RuntimeError("Parakeet returned no usable word-level timestamps")
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(
        json.dumps(transcript, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return transcript


def _timed_words(transcript: dict[str, Any]) -> list[tuple[str, float, float]]:
    words = []
    for item in transcript.get("words", []):
        if not isinstance(item, dict) or item.get("type", "word") != "word":
            continue
        text = str(item.get("text", "")).strip()
        try:
            start, end = float(item["start"]), float(item["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if text and end > start >= 0:
            words.append((text, start, end))
    return words


def captions_from_transcript(
    transcript: dict[str, Any], script: str, *, max_words: int = 3
) -> tuple[list[tuple[str, float, float]], float]:
    """Make compact captions and report how closely the audio matches the script."""
    timed_words = _timed_words(transcript)
    if not timed_words:
        raise RuntimeError("Parakeet returned no usable word-level timestamps")

    script_words = re.findall(r"\S+", script)
    expected = [word.casefold() for word in _TOKEN.findall(script)]
    heard = [word.casefold() for word, _, _ in timed_words for word in _TOKEN.findall(word)]
    similarity = SequenceMatcher(a=expected, b=heard, autojunk=False).ratio()
    display_words = script_words if expected == heard and len(script_words) == len(timed_words) else [
        word for word, _, _ in timed_words
    ]

    captions: list[tuple[str, float, float]] = []
    group: list[str] = []
    group_start = group_end = 0.0
    previous_end = 0.0
    for index, (heard_word, start, end) in enumerate(timed_words):
        # 4 s is the longest a caption may stay up (the sync.caption_duration gate).
        if group and (start - previous_end >= 0.35 or len(group) >= max_words or end - group_start > 4.0):
            captions.append((" ".join(group), group_start, group_end))
            group = []
        if not group:
            group_start = start
        group.append(display_words[index] if len(display_words) == len(timed_words) else heard_word)
        group_end = end
        previous_end = end
        if _END_PUNCTUATION.search(heard_word):
            captions.append((" ".join(group), group_start, group_end))
            group = []
    if group:
        captions.append((" ".join(group), group_start, group_end))
    return captions, similarity


def format_srt_timestamp(seconds: float) -> str:
    total_ms = max(0, round(float(seconds) * 1000))
    hours, remainder = divmod(total_ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    whole_seconds, milliseconds = divmod(remainder, 1000)
    return f"{hours:02}:{minutes:02}:{whole_seconds:02},{milliseconds:03}"


def write_srt(captions: list[tuple[str, float, float]], path: str | Path) -> Path:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for index, (text, start, end) in enumerate(captions, start=1):
        lines.extend(
            [
                str(index),
                f"{format_srt_timestamp(start)} --> {format_srt_timestamp(end)}",
                text,
                "",
            ]
        )
    output.write_text("\n".join(lines), encoding="utf-8")
    return output
