"""ElevenLabs text-to-speech narration provider (paid, credit-limited).

One request per script. There are no per-scene calls, no application retries
and no fallback provider here: a failed call raises so the caller can fail the
run instead of quietly spending the remaining credits on another route.

Raw narration is cached in a persistent shared directory, keyed by the exact
text and every synthesis setting that changes the audio. The cache is
independent of the music bed, the sound effects, the render folder and a
``--force`` re-render, so re-rendering a video never pays for the same
narration twice. Only a complete, measurable response is stored, atomically,
and a cross-platform file lock stops two identical concurrent requests from
both reaching the API. Byte-for-byte reuse comes from that cache, NOT from the
request seed: the seed is a provider hint that can bias a new take toward a
stable delivery, but ElevenLabs does not promise identical audio for two
separate requests, even with the same seed.

The key is read from ``ELEVENLABS_API_KEY`` (``.env`` is loaded through
``python-dotenv``); this module never reads, prints or embeds the key.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from filelock import FileLock

from pipeline.audio.openrouter_tts import TTSResult, measure_audio_duration
from pipeline.artifacts import atomic_write_json

#: Bumped when the request shape or the stored bytes change meaning.
CACHE_VERSION = "elevenlabs-tts-v1"

#: Documented pre-made voice: George (male, narrative).
DEFAULT_VOICE_ID = "JBFqnCBsd6RMkjVDRZzb"
DEFAULT_MODEL = "eleven_flash_v2_5"
DEFAULT_OUTPUT_FORMAT = "mp3_44100_128"
DEFAULT_TIMEOUT_SECONDS = 120.0

#: One recognisable narrator for every Sideplot video. These are the documented
#: ElevenLabs synthesis controls this model actually honours — the pre-made
#: voice and model above, plus voice settings and a request seed. Keeping them
#: in one place means an unset field cannot silently change the request shape.
#: The seed is a provider hint, not a determinism guarantee: a brand-new paid
#: request may still differ, so identical bytes are guaranteed by the cache
#: below, not by the seed. Slightly lower stability gives a more expressive
#: delivery; a high similarity boost holds it to the same voice identity. They
#: are delivery controls only: they do not prove or measure any emotion.
SIDEPLOT_NARRATOR_STABILITY = 0.45
SIDEPLOT_NARRATOR_SIMILARITY_BOOST = 0.75
SIDEPLOT_NARRATOR_SEED = 20261120

CACHE_ENV_VAR = "ELEVENLABS_TTS_CACHE_DIR"
#: Long enough for one whole-script request, short enough to fail a wedged run.
LOCK_TIMEOUT_SECONDS = 900.0
MAX_RESPONSE_BYTES = 40 * 1024 * 1024

#: Formats documented for the REST API, mapped to the container extension.
SUPPORTED_OUTPUT_FORMATS = {
    "mp3_44100_128": ".mp3",
    "mp3_44100_192": ".mp3",
    "mp3_44100_64": ".mp3",
    "mp3_22050_32": ".mp3",
    "wav_44100": ".wav",
}

_ENV_LOADED = False


def _load_env() -> None:
    """Load ``.env`` once through python-dotenv; the key is never read here."""
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    _ENV_LOADED = True
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - declared dependency is installed
        return
    load_dotenv(override=False)


def elevenlabs_key() -> str:
    """The configured API key, or an empty string. Never logged."""
    _load_env()
    return str(os.getenv("ELEVENLABS_API_KEY", "") or "").strip()


def _optional_float(name: str) -> float | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        print(f"      {name}={raw!r} is not a number; using the provider default")
        return None


def _optional_bool(name: str) -> bool | None:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return None
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    print(f"      {name}={raw!r} is not a boolean; using the provider default")
    return None


def _optional_int(name: str) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        print(f"      {name}={raw!r} is not an integer; using the provider default")
        return None


@dataclass(frozen=True)
class ElevenLabsTTSConfig:
    """Every synthesis setting that changes the returned audio."""

    voice_id: str = DEFAULT_VOICE_ID
    model: str = DEFAULT_MODEL
    output_format: str = DEFAULT_OUTPUT_FORMAT
    stability: float | None = None
    similarity_boost: float | None = None
    use_speaker_boost: bool | None = None
    language_code: str = ""
    apply_text_normalization: str = ""
    seed: int | None = None
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS

    def __post_init__(self) -> None:
        if self.output_format not in SUPPORTED_OUTPUT_FORMATS:
            raise ValueError(
                f"Unsupported ElevenLabs output_format {self.output_format!r}; "
                f"use one of {sorted(SUPPORTED_OUTPUT_FORMATS)}"
            )
        for name in ("stability", "similarity_boost"):
            value = getattr(self, name)
            if value is not None and not 0 <= value <= 1:
                raise ValueError(f"{name} must be between 0 and 1")
        if self.seed is not None and not 0 <= self.seed <= 4294967295:
            raise ValueError("seed must be between 0 and 4294967295")
        if self.apply_text_normalization not in {"", "auto", "on", "off"}:
            raise ValueError("apply_text_normalization must be auto, on, or off")
        if not 1 <= self.timeout_seconds <= 3600:
            raise ValueError("timeout_seconds must be between 1 and 3600")

    @classmethod
    def from_env(cls) -> "ElevenLabsTTSConfig":
        _load_env()
        timeout = _optional_float("ELEVENLABS_TTS_TIMEOUT")
        return cls(
            voice_id=os.getenv("ELEVENLABS_TTS_VOICE_ID", DEFAULT_VOICE_ID).strip()
            or DEFAULT_VOICE_ID,
            model=os.getenv("ELEVENLABS_TTS_MODEL", DEFAULT_MODEL).strip()
            or DEFAULT_MODEL,
            output_format=os.getenv(
                "ELEVENLABS_TTS_OUTPUT_FORMAT", DEFAULT_OUTPUT_FORMAT
            ).strip()
            or DEFAULT_OUTPUT_FORMAT,
            stability=_optional_float("ELEVENLABS_TTS_STABILITY"),
            similarity_boost=_optional_float("ELEVENLABS_TTS_SIMILARITY_BOOST"),
            use_speaker_boost=_optional_bool("ELEVENLABS_TTS_SPEAKER_BOOST"),
            language_code=os.getenv("ELEVENLABS_TTS_LANGUAGE_CODE", "").strip(),
            apply_text_normalization=os.getenv(
                "ELEVENLABS_TTS_TEXT_NORMALIZATION", ""
            ).strip(),
            seed=_optional_int("ELEVENLABS_TTS_SEED"),
            timeout_seconds=timeout if timeout is not None else DEFAULT_TIMEOUT_SECONDS,
        )

    @classmethod
    def for_sideplot_narration(
        cls,
        *,
        voice_id: str | None = None,
        model: str | None = None,
        output_format: str | None = None,
        stability: float | None = None,
        story_stability: float | None = None,
        similarity_boost: float | None = None,
        seed: int | None = None,
    ) -> "ElevenLabsTTSConfig":
        """The single Sideplot narrator, with operator and package overrides.

        ``stability``/``similarity_boost``/``seed`` are explicit package values;
        ``story_stability`` is the runner's delivery leaning for this story. The
        precedence is package value > operator env > story leaning > the stable
        narrator default, so an operator's explicit env choice is never undone
        by an inferred setting. None of these are provider emotion tags: Flash
        reads bracketed markup aloud, so story delivery comes from the supported
        voice settings and the script's own punctuation, never from a tag.
        """
        env = cls.from_env()
        resolved_stability = (
            stability
            if stability is not None
            else (
                env.stability
                if env.stability is not None
                else (
                    story_stability
                    if story_stability is not None
                    else SIDEPLOT_NARRATOR_STABILITY
                )
            )
        )
        return cls(
            voice_id=voice_id or env.voice_id,
            model=model or env.model,
            output_format=output_format or env.output_format,
            stability=resolved_stability,
            similarity_boost=(
                similarity_boost
                if similarity_boost is not None
                else (
                    env.similarity_boost
                    if env.similarity_boost is not None
                    else SIDEPLOT_NARRATOR_SIMILARITY_BOOST
                )
            ),
            use_speaker_boost=env.use_speaker_boost,
            language_code=env.language_code,
            apply_text_normalization=env.apply_text_normalization,
            seed=(
                seed
                if seed is not None
                else (env.seed if env.seed is not None else SIDEPLOT_NARRATOR_SEED)
            ),
            timeout_seconds=env.timeout_seconds,
        )

    @property
    def suffix(self) -> str:
        return SUPPORTED_OUTPUT_FORMATS[self.output_format]

    def voice_settings(self) -> dict[str, Any]:
        settings: dict[str, Any] = {}
        if self.stability is not None:
            settings["stability"] = self.stability
        if self.similarity_boost is not None:
            settings["similarity_boost"] = self.similarity_boost
        if self.use_speaker_boost is not None:
            settings["use_speaker_boost"] = self.use_speaker_boost
        return settings

    def synthesis_settings(self) -> dict[str, Any]:
        """The exact request settings, for the cache key and run reports."""
        return {
            "model": self.model,
            "voice_id": self.voice_id,
            "output_format": self.output_format,
            "voice_settings": self.voice_settings(),
            "language_code": self.language_code,
            "apply_text_normalization": self.apply_text_normalization,
            "seed": self.seed,
        }

    def cache_signature(self) -> str:
        return json.dumps(self.synthesis_settings(), sort_keys=True)


def cache_key(text: str, config: ElevenLabsTTSConfig) -> str:
    """Versioned key over the exact text and every synthesis setting."""
    payload = {
        "version": CACHE_VERSION,
        "provider": "elevenlabs",
        "text": text,
        "settings": config.synthesis_settings(),
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def resolve_cache_dir(explicit: str | Path | None = None) -> Path:
    """The persistent shared narration cache (never a render folder)."""
    if explicit:
        return Path(explicit).expanduser()
    configured = os.getenv(CACHE_ENV_VAR, "").strip()
    if configured:
        return Path(configured).expanduser()
    from core.config import PipelineConfig

    return Path(PipelineConfig.cache_dir).expanduser() / "elevenlabs_tts"


class ElevenLabsTTSProvider:
    """One-request narration with a validated, lock-protected shared cache."""

    def __init__(
        self,
        api_key: str,
        config: ElevenLabsTTSConfig | None = None,
        cache_dir: str | Path | None = None,
        client_factory: Callable[..., Any] | None = None,
        duration_reader: Callable[[Path], float] | None = None,
    ):
        self._api_key = str(api_key or "").strip()
        self.config = config or ElevenLabsTTSConfig.from_env()
        self.cache_dir = resolve_cache_dir(cache_dir)
        self._client_factory = client_factory
        # Resolved here (not as a default argument) so tests can patch the
        # module-level reader.
        self._duration_reader = duration_reader or measure_audio_duration
        #: True when the last ``synthesize`` call reused cached narration.
        self.cache_hit = False

    # -- public API --------------------------------------------------------

    def synthesize(self, text: str, output_path: str | Path) -> TTSResult:
        if not self._api_key:
            raise RuntimeError("ELEVENLABS_API_KEY is required for ElevenLabs narration")
        spoken = str(text or "")
        if not spoken.strip():
            raise ValueError("ElevenLabs TTS input text cannot be empty")

        self.cache_hit = False
        key = cache_key(spoken, self.config)
        cached = self.cache_dir / f"{key}{self.config.suffix}"
        lock_path = self.cache_dir / f"{key}.lock"
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise RuntimeError(
                f"Cannot create the ElevenLabs narration cache at {self.cache_dir}: {error}"
            ) from error

        with FileLock(str(lock_path), timeout=LOCK_TIMEOUT_SECONDS):
            duration = self._cached_duration(cached)
            if duration is None:
                duration = self._request_once(spoken, cached)
            else:
                self.cache_hit = True

        return self._deliver(cached, output_path, duration)

    # -- cache -------------------------------------------------------------

    def _cached_duration(self, cached: Path) -> float | None:
        """Measure a cached take; never replace paid audio automatically."""
        try:
            if not cached.is_file():
                return None
            if cached.stat().st_size <= 0:
                raise ValueError("empty file")
            duration = float(self._duration_reader(cached))
            if duration <= 0.0:
                raise ValueError("no duration")
            return duration
        except Exception as error:
            raise RuntimeError(
                f"Cannot validate cached ElevenLabs audio at {cached}; "
                "it was retained to avoid another paid request"
            ) from error

    def _write_metadata(self, cached: Path, text: str, duration: float) -> None:
        try:
            atomic_write_json(
                cached.with_suffix(cached.suffix + ".json"),
                {
                    "cache_version": CACHE_VERSION,
                    "provider": "elevenlabs",
                    "text": text,
                    "characters": len(text),
                    "duration_seconds": duration,
                    **self.config.synthesis_settings(),
                },
            )
        except Exception as error:  # noqa: BLE001 - metadata is informational
            print(f"      ElevenLabs cache metadata warning: {error}")

    # -- request -----------------------------------------------------------

    def _client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory(api_key=self._api_key)
        from elevenlabs import ElevenLabs

        return ElevenLabs(api_key=self._api_key)

    def _request_args(self, text: str) -> dict[str, Any]:
        args: dict[str, Any] = {
            "text": text,
            "voice_id": self.config.voice_id,
            "model_id": self.config.model,
            "output_format": self.config.output_format,
            # One paid request: no SDK-level retry, no fallback call.
            "request_options": {"max_retries": 0, "timeout_in_seconds": int(self.config.timeout_seconds)},
        }
        settings = self.config.voice_settings()
        if settings:
            from elevenlabs import VoiceSettings

            args["voice_settings"] = VoiceSettings(**settings)
        if self.config.language_code:
            args["language_code"] = self.config.language_code
        if self.config.apply_text_normalization:
            args["apply_text_normalization"] = self.config.apply_text_normalization
        if self.config.seed is not None:
            args["seed"] = self.config.seed
        return args

    def _request_once(self, text: str, cached: Path) -> float:
        """One synthesis request, stored atomically only when complete."""
        partial = self.cache_dir / f".{cached.name}.{uuid.uuid4().hex}.part"
        try:
            stream = self._client().text_to_speech.convert(**self._request_args(text))
            total = 0
            with partial.open("wb") as handle:
                for chunk in stream:
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_RESPONSE_BYTES:
                        raise RuntimeError("response exceeded the 40 MiB limit")
                    handle.write(chunk)
            if total <= 0:
                raise RuntimeError("returned empty audio")
            os.replace(partial, cached)
        except Exception as error:  # noqa: BLE001 - never cache a failure
            try:
                partial.unlink(missing_ok=True)
            except OSError:
                pass
            raise RuntimeError(f"ElevenLabs narration failed: {error}") from error
        try:
            duration = float(self._duration_reader(cached))
            if duration <= 0.0:
                raise ValueError("audio has no duration")
        except Exception as error:
            raise RuntimeError(
                f"ElevenLabs audio was saved at {cached}, but local validation failed; "
                "it was retained to avoid another paid request"
            ) from error
        self._write_metadata(cached, text, duration)
        return duration

    def _deliver(self, cached: Path, output_path: str | Path, duration: float) -> TTSResult:
        """Copy the cached take into the render folder (never a new request)."""
        output = Path(output_path)
        if output.suffix.lower() != cached.suffix.lower():
            output = output.with_name(output.name + cached.suffix)
        try:
            output.parent.mkdir(parents=True, exist_ok=True)
            if output.resolve() != cached.resolve():
                partial = output.with_name(f".{output.name}.{uuid.uuid4().hex}.tmp")
                try:
                    shutil.copy2(cached, partial)
                    os.replace(partial, output)
                finally:
                    partial.unlink(missing_ok=True)
        except OSError as error:
            raise RuntimeError(
                f"Cannot place ElevenLabs narration at {output}: {error}"
            ) from error
        return TTSResult(
            path=output,
            duration_seconds=duration,
            provider="elevenlabs",
            model=self.config.model,
        )
