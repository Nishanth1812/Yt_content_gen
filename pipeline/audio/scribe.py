"""Word-timed verbatim speech transcription for short-form captions."""

from __future__ import annotations

import hashlib
import json
import os
import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import requests


_END_PUNCTUATION = re.compile(r"[.!?][\"'’)]*$")
_TOKEN = re.compile(r"[\w’'-]+", re.UNICODE)
_ENDPOINT = "https://api.elevenlabs.io/v1/speech-to-text"


def transcribe_audio(audio_path: str | Path, cache_dir: str | Path) -> dict[str, Any]:
    """Call Scribe with verbatim word timestamps and cache by audio contents."""
    audio = Path(audio_path)
    if not audio.is_file():
        raise FileNotFoundError(f"Narration audio does not exist: {audio}")
    api_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("ELEVENLABS_API_KEY is required for word-timed captions")

    digest = hashlib.sha256(audio.read_bytes()).hexdigest()
    cache_file = Path(cache_dir) / f"{digest}.json"
    if cache_file.is_file():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(cached.get("words"), list):
                return cached
        except (OSError, TypeError, json.JSONDecodeError):
            pass

    with audio.open("rb") as handle:
        response = requests.post(
            _ENDPOINT,
            headers={"xi-api-key": api_key},
            files={"file": (audio.name, handle, "audio/wav")},
            data={
                "model_id": "scribe_v2",
                "diarize": "false",
                "tag_audio_events": "true",
                "timestamps_granularity": "word",
            },
            timeout=1800,
        )
    if response.status_code != 200:
        raise RuntimeError(f"Scribe returned HTTP {response.status_code}")
    result = response.json()
    if not isinstance(result, dict) or not isinstance(result.get("words"), list):
        raise RuntimeError("Scribe response did not contain word timestamps")
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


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
        raise RuntimeError("Scribe returned no usable word-level timestamps")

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
        if group and (start - previous_end >= 0.35 or len(group) >= max_words):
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
