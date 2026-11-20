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

Inline delivery directives (``[dramatic]``, ``[tense]``, ``[emphasis]``,
``[dramatic pause]``) are an ElevenLabs v3 feature. The Sideplot runner adds
them only when the resolved model actually supports them; the tagged text is
then the text that is hashed into the cache key and written to the cache
metadata. Generic callers pass their own text and are never given directives,
and non-v3 models never receive bracketed markup that could be read aloud.

The new narrator profile is scoped by the resolved model: only a v3 model can
carry story tone in those inline directives, so only it gets the fixed Lily
voice settings. Every other model (including the legacy Flash default) keeps
the exact pre-change delivery values, so older George/Flash packages and their
already-paid cache entries resolve byte-for-byte identically. Precedence is
explicit package value > explicit operator ``ELEVENLABS_TTS_*`` env value >
story leaning (legacy/non-v3 only) > profile default. New Sideplot packages
bake the Lily identity into their ``voice`` block, so a generic operator env
voice/model override never silently redirects them; that matches the pre-change
behaviour, where packages always carried their own explicit identity. Operators
who want a different narrator set the package's ``voice`` block (or the scoped
env vars on a package that has none).

The key is read from ``ELEVENLABS_API_KEY`` (``.env`` is loaded through
``python-dotenv``); this module never reads, prints or embeds the key.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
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

#: One recognisable narrator for every NEW Sideplot package: the user-selected
#: 2026-11-20 A/B sample (Lily, eleven_v3, rising-tension directives). The
#: generic defaults above are deliberately untouched so brief videos, older
#: packages that already carry an explicit voice, and any other TTS caller keep
#: their exact request shape and cache entries.
#: The seed is a provider hint, not a determinism guarantee: a brand-new paid
#: request may still differ, so identical bytes are guaranteed by the cache
#: below, not by the seed. These are delivery controls only: they do not prove
#: or measure any emotion. Model-supported inline directives carry story tone.
SIDEPLOT_NARRATOR_VOICE_ID = "pFZP5JQG7iQjIQuC4Bku"  # Lily - Velvety Actress
SIDEPLOT_NARRATOR_MODEL = "eleven_v3"
SIDEPLOT_NARRATOR_STABILITY = 0.42
SIDEPLOT_NARRATOR_SIMILARITY_BOOST = 0.78
SIDEPLOT_NARRATOR_USE_SPEAKER_BOOST = True
SIDEPLOT_NARRATOR_SEED = 20261121

#: The pre-change narrator delivery, kept verbatim so an older George/Flash
#: package (or any explicitly chosen non-v3 model) resolves to the exact same
#: request and cache key. Only a v3 model gets the Lily profile above; its
#: inline directives carry story tone, whereas Flash has no such control and
#: must keep the old leaning. ``use_speaker_boost`` did not exist in the legacy
#: request, so its default is ``None`` (the field is omitted entirely).
LEGACY_NARRATOR_STABILITY = 0.45
LEGACY_NARRATOR_SIMILARITY_BOOST = 0.75
LEGACY_NARRATOR_SEED = 20261120

#: The only model that understands ElevenLabs inline emotion directives. Every
#: other model (including the generic Flash default) gets plain prose.
V3_MODEL = "eleven_v3"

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


def _env_override(name: str) -> str:
    """An explicitly set env value, or '' when the operator did not set it.

    ``from_env`` folds an unset voice/model into the generic provider defaults,
    which cannot be told apart from an explicit choice. The Sideplot route reads
    the raw value so an operator override still wins without changing those
    generic defaults.
    """
    _load_env()
    return str(os.getenv(name, "") or "").strip()


def supports_emotion_tags(model: str | None) -> bool:
    """Whether the resolved model understands bracketed v3 delivery tags."""
    return str(model or "").strip().casefold() == V3_MODEL


def format_emotion_tags(tags: Any) -> str:
    """Render tags as de-duplicated bracketed directives, e.g. [dramatic] [tense].

    Non-sequences and empty entries are dropped, so malformed package data can
    never put a stray bracket into the spoken text.
    """
    if isinstance(tags, (str, bytes)) or not isinstance(tags, (list, tuple)):
        return ""
    rendered: list[str] = []
    seen: set[str] = set()
    for tag in tags:
        clean = str(tag).strip().strip("[]").strip().casefold()
        if clean and clean not in seen:
            seen.add(clean)
            rendered.append(f"[{clean}]")
    return " ".join(rendered)


def with_emotion_tags(text: str, model: str | None, tags: Any) -> str:
    """Prefix text with v3 directives only when the model supports them."""
    prefix = format_emotion_tags(tags)
    if not prefix or not supports_emotion_tags(model):
        return text
    return f"{prefix} {text}"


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
        use_speaker_boost: bool | None = None,
        seed: int | None = None,
    ) -> "ElevenLabsTTSConfig":
        """The Sideplot narrator, with package, operator and profile precedence.

        ``stability``/``similarity_boost``/``use_speaker_boost``/``seed`` are
        explicit package values; ``story_stability`` is the runner's legacy
        delivery leaning, passed only for non-v3 models (v3 carries story tone
        in supported inline directives). Precedence is package value > explicit
        operator env value > story leaning > profile default. The profile is
        chosen by the resolved model: Lily/v3 for v3, the pre-change values for
        every other model so a legacy George/Flash package keeps its paid cache
        entry. An explicit operator choice is never undone by an inferred one.

        ``from_env`` folds an unset voice/model into the generic defaults, so
        the raw env values are read here to tell "operator chose a voice/model"
        apart from "no choice made" without altering any generic caller. A
        voice-only env override keeps the v3 Sideplot model (and its profile);
        set ``ELEVENLABS_TTS_MODEL`` as well to opt into the legacy delivery.
        """
        env = cls.from_env()
        env_voice = _env_override("ELEVENLABS_TTS_VOICE_ID")
        env_model = _env_override("ELEVENLABS_TTS_MODEL")
        env_format = _env_override("ELEVENLABS_TTS_OUTPUT_FORMAT")
        resolved_model = model or env_model or SIDEPLOT_NARRATOR_MODEL
        lily = supports_emotion_tags(resolved_model)
        default_stability = (
            SIDEPLOT_NARRATOR_STABILITY if lily else LEGACY_NARRATOR_STABILITY
        )
        default_similarity = (
            SIDEPLOT_NARRATOR_SIMILARITY_BOOST
            if lily
            else LEGACY_NARRATOR_SIMILARITY_BOOST
        )
        default_boost = SIDEPLOT_NARRATOR_USE_SPEAKER_BOOST if lily else None
        default_seed = SIDEPLOT_NARRATOR_SEED if lily else LEGACY_NARRATOR_SEED
        resolved_stability = (
            stability
            if stability is not None
            else (
                env.stability
                if env.stability is not None
                else (
                    story_stability
                    if story_stability is not None
                    else default_stability
                )
            )
        )
        return cls(
            voice_id=voice_id or env_voice or SIDEPLOT_NARRATOR_VOICE_ID,
            model=resolved_model,
            output_format=output_format or env_format or env.output_format,
            stability=resolved_stability,
            similarity_boost=(
                similarity_boost
                if similarity_boost is not None
                else (
                    env.similarity_boost
                    if env.similarity_boost is not None
                    else default_similarity
                )
            ),
            use_speaker_boost=(
                use_speaker_boost
                if use_speaker_boost is not None
                else (
                    env.use_speaker_boost
                    if env.use_speaker_boost is not None
                    else default_boost
                )
            ),
            language_code=env.language_code,
            apply_text_normalization=env.apply_text_normalization,
            seed=(
                seed
                if seed is not None
                else (env.seed if env.seed is not None else default_seed)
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
                    # Provenance records exactly what was submitted, including
                    # any v3 directives, so a tagged take can never be mistaken
                    # for the clean caption script or an untagged request.
                    "text": text,
                    "directives": re.findall(r"\[[^\[\]]+\]", text),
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
