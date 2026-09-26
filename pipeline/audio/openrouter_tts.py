"""OpenRouter speech provider for expressive Fish Audio narration."""

from __future__ import annotations

import base64
import mimetypes
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import requests


DEFAULT_MODEL = "fish-audio/s2.1-pro-free:free"
DEFAULT_ENDPOINT = "https://openrouter.ai/api/v1/audio/speech"
MAX_REFERENCE_BYTES = 15 * 1024 * 1024
MAX_RESPONSE_BYTES = 20 * 1024 * 1024


@dataclass(frozen=True)
class OpenRouterTTSConfig:
    model: str = DEFAULT_MODEL
    voice: str = ""
    response_format: str = "mp3"
    endpoint: str = DEFAULT_ENDPOINT
    timeout_seconds: float = 60.0
    reference_audio: str = ""
    reference_text: str = ""

    @classmethod
    def from_env(cls) -> "OpenRouterTTSConfig":
        response_format = os.getenv("OPENROUTER_TTS_RESPONSE_FORMAT", "mp3").strip().lower()
        if response_format not in {"mp3", "pcm", "wav"}:
            response_format = "mp3"
        try:
            timeout = max(1.0, min(180.0, float(os.getenv("OPENROUTER_TTS_TIMEOUT", "60"))))
        except ValueError:
            timeout = 60.0
        return cls(
            model=os.getenv("OPENROUTER_TTS_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL,
            voice=os.getenv("OPENROUTER_TTS_VOICE", "").strip(),
            response_format=response_format,
            endpoint=os.getenv("OPENROUTER_TTS_ENDPOINT", DEFAULT_ENDPOINT).strip() or DEFAULT_ENDPOINT,
            timeout_seconds=timeout,
            reference_audio=os.getenv("OPENROUTER_TTS_REFERENCE_AUDIO", "").strip(),
            reference_text=os.getenv("OPENROUTER_TTS_REFERENCE_TEXT", "").strip(),
        )


@dataclass(frozen=True)
class TTSResult:
    path: Path
    duration_seconds: float
    provider: str
    model: str
    generation_id: str = ""


def _reference_parts(config: OpenRouterTTSConfig) -> list[dict[str, Any]]:
    if not config.reference_audio:
        return []
    reference = Path(config.reference_audio).expanduser()
    if not reference.is_file():
        raise ValueError(f"TTS reference audio does not exist: {reference}")
    if reference.stat().st_size > MAX_REFERENCE_BYTES:
        raise ValueError("TTS reference audio is larger than 15 MiB")
    encoded = base64.b64encode(reference.read_bytes()).decode("ascii")
    mime_type = mimetypes.guess_type(reference.name)[0] or "audio/wav"
    parts: list[dict[str, Any]] = [
        {
            "type": "input_audio",
            "input_audio": {"data": f"data:{mime_type};base64,{encoded}"},
        }
    ]
    if config.reference_text:
        parts.append({"type": "text", "text": config.reference_text[:2000]})
    return parts


def build_speech_payload(text: str, config: OpenRouterTTSConfig) -> dict[str, Any]:
    """Build the documented OpenRouter speech request without credentials."""
    spoken_text = str(text or "").strip()
    if not spoken_text:
        raise ValueError("TTS input text cannot be empty")
    payload: dict[str, Any] = {
        "model": config.model,
        "input": spoken_text,
        "response_format": config.response_format,
    }
    if config.voice:
        payload["voice"] = config.voice
    references = _reference_parts(config)
    if references:
        payload["input_references"] = references
    return payload


def measure_audio_duration(path: Path) -> float:
    """Read a compressed or uncompressed audio duration through pydub."""
    from pydub import AudioSegment

    with Path(path).open("rb") as source:
        audio = AudioSegment.from_file(source)
    return len(audio) / 1000.0


class OpenRouterTTSProvider:
    """Small injectable provider wrapper around OpenRouter's raw audio API."""

    def __init__(
        self,
        api_key: str,
        config: OpenRouterTTSConfig | None = None,
        requester: Callable[..., Any] = requests.post,
        duration_reader: Callable[[Path], float] = measure_audio_duration,
    ):
        self._api_key = str(api_key or "").strip()
        self.config = config or OpenRouterTTSConfig.from_env()
        self._requester = requester
        self._duration_reader = duration_reader

    def synthesize(self, text: str, output_path: str | Path) -> TTSResult:
        if not self._api_key:
            raise RuntimeError("OpenRouter TTS is not configured")

        output = Path(output_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        response = self._requester(
            self.config.endpoint,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
            json=build_speech_payload(text, self.config),
            timeout=self.config.timeout_seconds,
        )
        status_code = int(getattr(response, "status_code", 0) or 0)
        if status_code < 200 or status_code >= 300:
            raise RuntimeError(f"OpenRouter TTS request failed with HTTP {status_code}")

        content = bytes(getattr(response, "content", b"") or b"")
        if not content:
            raise RuntimeError("OpenRouter TTS returned empty audio")
        if len(content) > MAX_RESPONSE_BYTES:
            raise RuntimeError("OpenRouter TTS response exceeded the 20 MiB limit")

        temporary = output.with_name(f".{output.name}.partial")
        try:
            temporary.write_bytes(content)
            duration = float(self._duration_reader(temporary))
            if duration <= 0.0:
                raise RuntimeError("OpenRouter TTS returned audio with no duration")
            temporary.replace(output)
        finally:
            if temporary.exists():
                temporary.unlink()

        headers = getattr(response, "headers", {}) or {}
        generation_id = str(headers.get("X-Generation-Id", ""))
        return TTSResult(
            path=output,
            duration_seconds=duration,
            provider="openrouter",
            model=self.config.model,
            generation_id=generation_id,
        )
