"""OpenRouter speech provider for expressive Fish Audio narration.

The live endpoint accepts only ``mp3`` or ``pcm`` as ``response_format``;
``wav`` is rejected with HTTP 400 and headerless PCM must never be written
under an ``.mp3`` extension (nothing downstream can decode that).
"""

from __future__ import annotations

import base64
import mimetypes
import os
import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import requests
from core.subprocess_runner import run_checked


DEFAULT_MODEL = "fish-audio/s2.1-pro-free:free"
HEYGEN_TURBO_FREE_MODEL = "heygen/heygen-voice-1-turbo:free"
DEFAULT_ENDPOINT = "https://openrouter.ai/api/v1/audio/speech"
#: The only formats the live API documents; anything else is a 400.
SUPPORTED_RESPONSE_FORMATS = frozenset({"mp3", "pcm"})
DEFAULT_RESPONSE_FORMAT = "mp3"
MAX_REFERENCE_BYTES = 15 * 1024 * 1024
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
#: PCM is 24 kHz by default; HeyGen Turbo Free returns 44.1 kHz mono.
PCM_SAMPLE_RATE = 24000
PCM_SAMPLE_WIDTH = 2
PCM_CHANNELS = 1
CANONICAL_WAV_SAMPLE_RATE = 48000
CANONICAL_WAV_CHANNELS = 2
RETRYABLE_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})
MAX_RETRY_DELAY_SECONDS = 30.0


def _normalise_response_format(value: Any) -> str:
    """Coerce any requested format to one the API actually accepts."""
    text = str(value or "").strip().lower()
    return text if text in SUPPORTED_RESPONSE_FORMATS else DEFAULT_RESPONSE_FORMAT


@dataclass(frozen=True)
class OpenRouterTTSConfig:
    model: str = DEFAULT_MODEL
    voice: str = ""
    style_instruction: str = ""
    response_format: str = DEFAULT_RESPONSE_FORMAT
    endpoint: str = DEFAULT_ENDPOINT
    timeout_seconds: float = 60.0
    reference_audio: str = ""
    reference_text: str = ""
    #: The rejected ``OPENROUTER_TTS_RESPONSE_FORMAT`` value, if any. Kept so
    #: a bad env var is visible in the run instead of silently disappearing.
    response_format_fallback: str = ""
    #: Retries (after the first attempt) on HTTP 429/5xx and transport errors.
    max_retries: int = 3
    retry_base_seconds: float = 1.0

    def __post_init__(self) -> None:
        if self.model == HEYGEN_TURBO_FREE_MODEL:
            object.__setattr__(self, "response_format", "pcm")
            return
        requested = str(self.response_format or "").strip().lower()
        if requested not in SUPPORTED_RESPONSE_FORMATS:
            object.__setattr__(self, "response_format", DEFAULT_RESPONSE_FORMAT)
            if not self.response_format_fallback:
                object.__setattr__(
                    self, "response_format_fallback", requested or "invalid"
                )

    @classmethod
    def from_env(cls) -> "OpenRouterTTSConfig":
        # Pass the raw value through: ``__post_init__`` owns the fallback so a
        # rejected format is always recorded (and therefore printed) here.
        raw_format = str(
            os.getenv("OPENROUTER_TTS_RESPONSE_FORMAT", DEFAULT_RESPONSE_FORMAT) or ""
        ).strip()
        try:
            timeout = max(1.0, min(180.0, float(os.getenv("OPENROUTER_TTS_TIMEOUT", "60"))))
        except ValueError:
            timeout = 60.0
        config = cls(
            model=os.getenv("OPENROUTER_TTS_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL,
            voice=os.getenv("OPENROUTER_TTS_VOICE", "").strip(),
            response_format=raw_format,
            endpoint=os.getenv("OPENROUTER_TTS_ENDPOINT", DEFAULT_ENDPOINT).strip() or DEFAULT_ENDPOINT,
            timeout_seconds=timeout,
            reference_audio=os.getenv("OPENROUTER_TTS_REFERENCE_AUDIO", "").strip(),
            reference_text=os.getenv("OPENROUTER_TTS_REFERENCE_TEXT", "").strip(),
        )
        if config.response_format_fallback:
            print(
                "      OPENROUTER_TTS_RESPONSE_FORMAT="
                f"{config.response_format_fallback!r} is not supported "
                f"(use one of {sorted(SUPPORTED_RESPONSE_FORMATS)}); using 'mp3'"
            )
        return config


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
        "input": (
            f"[{config.style_instruction.strip()}] {spoken_text}"
            if config.style_instruction.strip()
            else spoken_text
        ),
        # Never forward an unsupported format, even for a hand-built config.
        "response_format": _normalise_response_format(config.response_format),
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


def _ffmpeg_binary() -> str | None:
    """Resolve ffmpeg without duplicating the known-install search path."""
    try:
        from pipeline.audio.mixdown import _ffmpeg_binary as resolve

        return resolve()
    except Exception:  # noqa: BLE001 - the caller raises a clear error
        return None


def pcm_to_wav(
    raw_path: str | Path,
    wav_path: str | Path,
    sample_rate: int = PCM_SAMPLE_RATE,
    channels: int = PCM_CHANNELS,
) -> str:
    """Wrap headerless PCM in a canonical 48 kHz WAV using ffmpeg.

    Raises ``RuntimeError`` naming the source file when ffmpeg is missing or
    refuses the payload; raw PCM is never left masquerading as an mp3.
    """
    source = Path(raw_path)
    destination = Path(wav_path)
    ffmpeg = _ffmpeg_binary()
    if ffmpeg is None:
        raise RuntimeError(
            f"Cannot convert raw PCM narration {source} to WAV: ffmpeg not found"
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "s16le",
        "-ar",
        str(int(sample_rate)),
        "-ac",
        str(int(channels)),
        "-i",
        str(source),
        "-ar",
        str(CANONICAL_WAV_SAMPLE_RATE),
        "-ac",
        str(CANONICAL_WAV_CHANNELS),
        "-c:a",
        "pcm_s16le",
        str(destination),
    ]
    try:
        run_checked(command, timeout_s=300, label="convert audio")
    except Exception as error:  # noqa: BLE001 - re-raised with the file name
        raise RuntimeError(
            f"Cannot convert raw PCM narration {source} to WAV: {error}"
        ) from error
    if not destination.is_file() or destination.stat().st_size <= 0:
        raise RuntimeError(
            f"Cannot convert raw PCM narration {source} to WAV: empty output"
        )
    return str(destination)


class OpenRouterTTSProvider:
    """Small injectable provider wrapper around OpenRouter's raw audio API."""

    def __init__(
        self,
        api_key: str,
        config: OpenRouterTTSConfig | None = None,
        requester: Callable[..., Any] = requests.post,
        duration_reader: Callable[[Path], float] = measure_audio_duration,
        sleeper: Callable[[float], None] = time.sleep,
        fallback: Callable[[str, Path], "TTSResult"] | None = None,
    ):
        self._api_key = str(api_key or "").strip()
        self.config = config or OpenRouterTTSConfig.from_env()
        self._requester = requester
        self._duration_reader = duration_reader
        self._sleep = sleeper
        #: Called with ``(text, output_path)`` when every retry is exhausted; its result is returned as-is.
        self._fallback = fallback

    def _retry_delay(self, attempt: int, response: Any = None) -> float:
        """Exponential backoff with full jitter; a server Retry-After wins (capped)."""
        retry_after = (getattr(response, "headers", None) or {}).get("Retry-After")
        try:
            if retry_after is not None:
                return min(MAX_RETRY_DELAY_SECONDS, max(0.0, float(retry_after)))
        except (TypeError, ValueError):
            pass
        base = self.config.retry_base_seconds * (2 ** attempt)
        return min(MAX_RETRY_DELAY_SECONDS, base + random.uniform(0.0, base))

    def _post_with_retry(self, text: str) -> Any:
        """POST the speech request, retrying 429/5xx/transport failures with backoff + jitter."""
        last_error: Exception | None = None
        for attempt in range(max(0, self.config.max_retries) + 1):
            response = None
            try:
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
                if status_code not in RETRYABLE_STATUSES:
                    return response
                detail = (getattr(response, "text", "") or "")[:200].strip()
                last_error = RuntimeError(f"OpenRouter TTS request failed with HTTP {status_code}" + (f": {detail}" if detail else ""))
            except (requests.ConnectionError, requests.Timeout) as error:
                last_error = RuntimeError(f"OpenRouter TTS transport error: {error}")
            if attempt < self.config.max_retries:
                self._sleep(self._retry_delay(attempt, response))
        assert last_error is not None
        raise last_error

    def _request_targets(self, output: Path) -> tuple[Path, Path | None, Path | None]:
        """Return ``(payload_path, pcm_path, wav_path)`` for this format.

        The returned ``payload_path`` always carries an extension that matches
        its real content: ``.mp3`` for encoded audio, ``.pcm`` for raw PCM.
        """
        response_format = _normalise_response_format(self.config.response_format)
        if response_format == "pcm":
            raw = output.with_suffix(".pcm")
            return raw, raw, output.with_suffix(".wav")
        return output.with_suffix(".mp3"), None, None

    def synthesize(self, text: str, output_path: str | Path) -> TTSResult:
        if not self._api_key:
            raise RuntimeError("OpenRouter TTS is not configured")

        output = Path(output_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        payload_path, pcm_path, wav_path = self._request_targets(output)
        try:
            response = self._post_with_retry(text)
        except RuntimeError:
            if self._fallback is None:
                raise
            return self._fallback(text, output)
        status_code = int(getattr(response, "status_code", 0) or 0)
        if status_code < 200 or status_code >= 300:
            detail = (getattr(response, "text", "") or "")[:400].strip()
            suffix = f": {detail}" if detail else ""
            raise RuntimeError(f"OpenRouter TTS request failed with HTTP {status_code}{suffix}")

        content = bytes(getattr(response, "content", b"") or b"")
        if not content:
            raise RuntimeError("OpenRouter TTS returned empty audio")
        if len(content) > MAX_RESPONSE_BYTES:
            raise RuntimeError("OpenRouter TTS response exceeded the 20 MiB limit")

        headers = getattr(response, "headers", {}) or {}
        generation_id = str(headers.get("X-Generation-Id", ""))
        final_path = payload_path

        if pcm_path is not None:
            # Headerless PCM: keep the raw bytes in a .pcm file, then wrap
            # them in a WAV so every downstream decoder sees real audio.
            raw_partial = pcm_path.with_name(f".{pcm_path.name}.partial")
            wav_partial = (
                wav_path.with_name(f".{wav_path.name}.partial.wav")
                if wav_path is not None
                else payload_path
            )
            succeeded = False
            try:
                raw_partial.write_bytes(content)
                raw_partial.replace(pcm_path)
                sample_rate = (
                    44100
                    if self.config.model == HEYGEN_TURBO_FREE_MODEL
                    else PCM_SAMPLE_RATE
                )
                pcm_to_wav(pcm_path, wav_partial, sample_rate=sample_rate)
                duration = float(self._duration_reader(wav_partial))
                if duration <= 0.0:
                    raise RuntimeError("OpenRouter TTS returned audio with no duration")
                wav_partial.replace(wav_path if wav_path is not None else payload_path)
                final_path = wav_path if wav_path is not None else payload_path
                succeeded = True
            finally:
                for leftover in (raw_partial, wav_partial):
                    try:
                        if leftover.exists() and leftover != final_path:
                            leftover.unlink()
                    except OSError:
                        pass
                if succeeded:
                    try:
                        if pcm_path.exists():
                            pcm_path.unlink()
                    except OSError:
                        pass
        else:
            temporary = payload_path.with_name(f".{payload_path.name}.partial")
            try:
                temporary.write_bytes(content)
                duration = float(self._duration_reader(temporary))
                if duration <= 0.0:
                    raise RuntimeError("OpenRouter TTS returned audio with no duration")
                temporary.replace(payload_path)
            finally:
                if temporary.exists():
                    temporary.unlink()

        return TTSResult(
            path=final_path,
            duration_seconds=duration,
            provider="openrouter",
            model=self.config.model,
            generation_id=generation_id,
        )
