"""Unified audio processor for the PlotFlicks pipeline.

Combines all audio stages into a single pipeline:

1. TTS generation with a pinned voice (single call per video, segmented
   fallback), see :mod:`pipeline.audio.openrouter_tts`
2. Measured word-level timing (``faster-whisper``) via
   :mod:`pipeline.audio.aligner`
3. Voice-drift measurement across the finished narration via
   :mod:`pipeline.audio.voice_lock`
4. One final EBU R128 master (ducked music + limited SFX + two-pass
   loudnorm) via :mod:`pipeline.audio.mixdown`

Provides a simple interface: :func:`process_audio` and
:meth:`AudioProcessor.process`.

Returns: (audio_path, duration, stages_completed)
"""
import json
import os
import shutil
import tempfile
import uuid
import wave
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from filelock import FileLock

from core.config import AUDIO_PRESETS, PipelineConfig
from core.subprocess_runner import run_checked
from pipeline.artifacts import atomic_write_json, content_hash, file_hash
from pipeline.audio import mixdown
from pipeline.audio.aligner import (
    WordAlignment,
    align_from_timeline,
    align_narration,
)
from pipeline.audio.elevenlabs_tts import (
    ElevenLabsTTSConfig,
    ElevenLabsTTSProvider,
    elevenlabs_key,
    resolve_cache_dir,
)
from pipeline.audio.openrouter_tts import (
    OpenRouterTTSConfig,
    OpenRouterTTSProvider,
)
from pipeline.audio.timeline import (
    AudioTimeline,
    TimedNarrationSegment,
    compose_segment_audio,
)
from pipeline.audio.voice_lock import (
    DEFAULT_DRIFT_THRESHOLD,
    DriftReport,
    VoiceAnchor,
    measure_segment_drift,
    resolve_voice_anchor,
)
from pipeline.performance_plan import PerformancePlan, build_performance_plan

from pipeline.audio_generator import generate_enhanced_audio
from pipeline.audio_sfx_mixer import mix_audio_for_video
from pipeline.background_music_mixer import BackgroundMusicMixer, add_background_music


#: Bumped whenever the audio production path changes shape. A cache entry
#: written by the old per-segment/estimated-timing code must never be reused.
AUDIO_CACHE_VERSION = "voice-lock-v1"
#: Cross-process lock while validating or publishing a shared cache WAV (mirrors ElevenLabs).
AUDIO_CACHE_LOCK_TIMEOUT_SECONDS = 900.0

DEFAULT_TARGET_LUFS = -14.0
DEFAULT_TRUE_PEAK_DB = -1.0
DEFAULT_LRA = 7.0
NARRATION_SAMPLE_RATE = 48000
MASTER_SAMPLE_RATE = 48000
DEFAULT_ALIGNMENT_MODEL = "tiny.en"
SEGMENT_CROSSFADE_MS = 25
#: Optional knobs layered on top of ``AUDIO_PRESETS`` / ``PipelineConfig``.
DEFAULT_MUSIC_GAIN_DB = -2.0
DEFAULT_SFX_GAIN_DB = -6.0
MUSIC_BED_GAIN_DB = -8.0

#: Short, neutral, plain-declarative reference text used when the run has no
#: voice anchor yet. It is synthesised once, then used as the ``input_references``
#: clip for every narration call (measured: keeps same-voice similarity at
#: ~0.96 instead of ~0.71 when calls are re-rolled without a reference).
VOICE_ANCHOR_TEXT = (
    "Every door in the building was locked before eight. "
    "The keys were kept in a grey box beside the stairs. "
    "Nobody asked who took them."
)
#: Anchor media is written here, next to ``assets/audio/voice_anchor.txt``.
VOICE_ANCHOR_SAMPLE_RATE = 44100


def _configured_openrouter_key() -> str:
    """Read the provider key without coupling audio to the global key-ring module."""
    return str(os.getenv("OPENROUTER_API_KEY", "") or "").strip()


class _OpenRouterEnvKeys:
    @property
    def has_keys(self) -> bool:
        return bool(_configured_openrouter_key())

    def current(self) -> str:
        return _configured_openrouter_key()


def openrouter_keys() -> _OpenRouterEnvKeys:
    """Compatibility seam for callers/tests that patch the old provider hook."""
    return _OpenRouterEnvKeys()


# ---------------------------------------------------------------------------
# Media helpers
# ---------------------------------------------------------------------------


def convert_to_wav(
    src: str | Path,
    dst: str | Path,
    sample_rate: int = NARRATION_SAMPLE_RATE,
    channels: int = 2,
) -> str:
    """Transcode any provider output into a canonical PCM WAV with ffmpeg.

    Lives here (not in ``mixdown``) because it is the processor's contract
    with the providers: whatever bytes they hand back, the rest of the
    pipeline always sees a 48 kHz WAV.
    """
    source = Path(src)
    destination = Path(dst)
    if not source.is_file():
        raise FileNotFoundError(f"Cannot convert missing audio file: {source}")

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.stem}.convert.wav")
    command = [
        mixdown._ffmpeg_binary(),  # same resolver as the mixdown chain
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
        "-ar",
        str(int(sample_rate)),
        "-ac",
        str(int(channels)),
        "-c:a",
        "pcm_s16le",
        str(temporary),
    ]
    try:
        run_checked(command, timeout_s=300, label="convert audio")
        if not temporary.is_file() or temporary.stat().st_size <= 0:
            raise RuntimeError(f"ffmpeg produced no audio for {source}")
        os.replace(temporary, destination)
    except Exception as error:  # noqa: BLE001 - re-raised with the file name
        raise RuntimeError(
            f"Could not convert {source} to a {sample_rate} Hz WAV: {error}"
        ) from error
    finally:
        try:
            if temporary.exists():
                temporary.unlink()
        except OSError:
            pass
    return str(destination)


def _write_silent_wav(
    path: str | Path,
    duration: float,
    sample_rate: int = MASTER_SAMPLE_RATE,
    channels: int = 2,
) -> str:
    """Write digital silence, used as the base track for an SFX-only stem."""
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    frames = int(max(0.05, float(duration)) * sample_rate)
    with wave.open(str(output), "wb") as handle:
        handle.setnchannels(int(channels))
        handle.setsampwidth(2)
        handle.setframerate(int(sample_rate))
        handle.writeframes(b"\x00" * (frames * channels * 2))
    return str(output)


def _read_audio_duration(path: str | Path, fallback: float) -> float:
    """Measure an audio file without importing a heavyweight media decoder."""
    try:
        with wave.open(str(path), "rb") as source:
            rate = source.getframerate()
            if rate:
                return source.getnframes() / rate
    except (OSError, EOFError, wave.Error):
        pass
    try:
        from pydub import AudioSegment

        return len(AudioSegment.from_file(str(path))) / 1000.0
    except Exception:  # noqa: BLE001 - any decoder failure means "unknown"
        return fallback


def _proportional_spans(texts: Sequence[str], duration: float) -> list[tuple[float, float]]:
    """Split ``duration`` across segments by character weight."""
    weights = [max(1, len(str(text))) for text in texts]
    total = float(sum(weights)) or 1.0
    cursor = 0.0
    spans: list[tuple[float, float]] = []
    for weight in weights:
        end = cursor + max(0.0, float(duration)) * (weight / total)
        spans.append((round(cursor, 3), round(end, 3)))
        cursor = end
    return spans


def build_measured_timeline(
    plan: PerformancePlan,
    alignment: WordAlignment,
    duration_seconds: float = 0.0,
) -> AudioTimeline:
    """Build an :class:`AudioTimeline` from measured alignment spans.

    Segment ids and delivery metadata come from the performance plan; the
    start/end values come from the aligned word stream, so the video tracks
    the speech instead of an estimate.
    """
    if plan is None or not plan.segments:
        raise ValueError("A measured timeline requires a performance plan")

    spans = alignment.spans_for([segment.text for segment in plan.segments])
    try:
        total = float(duration_seconds)
    except (TypeError, ValueError):
        total = 0.0
    if total <= 0.0:
        total = float(alignment.audio_duration or 0.0)

    timed: list[TimedNarrationSegment] = []
    cursor = 0.0
    for segment, (start, end) in zip(plan.segments, spans):
        begin = max(0.0, float(start), cursor)
        finish = max(float(end), begin)
        if total > 0.0:
            begin = min(begin, max(0.0, total - 0.01))
            finish = min(max(finish, begin + 0.01), total)
        timed.append(
            TimedNarrationSegment(
                segment_id=segment.segment_id,
                start=round(begin, 3),
                end=round(finish, 3),
                emotion=segment.emotion,
                beat_role=segment.beat_role,
            )
        )
        cursor = finish

    timeline_duration = max(total, cursor, 0.0)
    return AudioTimeline(
        duration_seconds=round(timeline_duration, 3),
        segments=tuple(timed),
    )


def _resolve_target_loudness(
    config: Any, override: float | None = None
) -> float:
    """Target LUFS from an explicit knob, then ``AUDIO_PRESETS``."""
    candidates: list[Any] = [override, getattr(config, "target_loudness", None)]
    preset_name = str(getattr(config, "audio_preset", "dramatic") or "dramatic")
    preset = AUDIO_PRESETS.get(preset_name) or AUDIO_PRESETS.get("dramatic")
    if preset is not None:
        candidates.append(getattr(preset, "target_loudness", None))
    candidates.append(DEFAULT_TARGET_LUFS)
    for candidate in candidates:
        if candidate is None:
            continue
        try:
            value = float(candidate)
        except (TypeError, ValueError):
            continue
        if value < 0.0:
            return value
    return DEFAULT_TARGET_LUFS


def _resolve_float(config: Any, attribute: str, default: float) -> float:
    try:
        return float(getattr(config, attribute, default))
    except (TypeError, ValueError):
        return float(default)


def _config_with_anchor(
    tts_config: OpenRouterTTSConfig | None,
    anchor: VoiceAnchor | None,
) -> OpenRouterTTSConfig | None:
    """Pin the resolved anchor onto the provider config (reference parts)."""
    if anchor is None or not anchor.audio_path:
        return tts_config
    base = tts_config or OpenRouterTTSConfig.from_env()
    if base.reference_audio:
        return base
    return OpenRouterTTSConfig(
        model=base.model,
        voice=base.voice,
        response_format=base.response_format,
        endpoint=base.endpoint,
        timeout_seconds=base.timeout_seconds,
        reference_audio=anchor.audio_path,
        reference_text=base.reference_text or anchor.reference_text,
    )


class AudioProcessor:
    """
    Unified audio processing pipeline for PlotFlicks videos.

    Stages (all configurable via PipelineConfig):
    - TTS generation with one pinned voice
    - Measured word-level alignment of the narration
    - Voice-drift measurement across the narration
    - One final loudness-normalised master (voice + ducked music + SFX)
    """

    def __init__(self, config: PipelineConfig = None):
        self.config = config or PipelineConfig

        # Stage enable/disable from config
        self.enable_tts = True
        self.enable_processing = True
        self.enable_sfx = True
        self.enable_music = getattr(self.config, "use_background_music", True)
        self._music_mood = "tense"
        self._tts_metadata: dict[str, Any] = {
            "tts_provider": "",
            "tts_model": "",
            "fallback_used": False,
        }
        self._audio_timeline: AudioTimeline | None = None
        self._alignment: WordAlignment | None = None
        self._drift: DriftReport | None = None
        self._loudness: mixdown.LoudnessMeasurement | None = None
        self._tts_calls = 0
        self._tts_mode = ""
        self._spoken_script = ""
        self._narration_measured = False
        self._voice_anchor: VoiceAnchor | None = None
        self._anchor_mint_attempted = False

    # -- public API --------------------------------------------------------

    def process(
        self,
        text: str,
        archetype_name: str,
        duration: float,
        audio_prompt_path: Optional[str] = None,
        music_mood: str = "tense",
        output_dir: Optional[str] = None,
        performance_plan: Optional[PerformancePlan] = None,
        required_tts_model: str | None = None,
        tts_config: OpenRouterTTSConfig | None = None,
        tts_provider: str | None = None,
    ) -> Tuple[Optional[str], float, Dict[str, Any]]:
        """
        Process full audio pipeline.

        Args:
            text: Script text for TTS
            archetype_name: Story archetype for voice styling
            duration: Target video duration in seconds
            audio_prompt_path: Optional reference audio for voice cloning
            music_mood: Mood for background music selection
            tts_provider: Explicit narration provider for this run
                (``openrouter``, ``elevenlabs``, ...); defaults to config

        Returns:
            (final_audio_path, actual_duration, stages_completed_dict)
        """
        stages: Dict[str, Any] = {
            "tts": False,
            "processing": False,
            "sfx": False,
            "music": False,
            "cache_hit": False,
            "tts_provider": "",
            "tts_model": "",
            "fallback_used": False,
            "audio_timeline": None,
            "alignment": None,
            "alignment_method": "",
            "script_ratio": 0.0,
            "drift": None,
            "tts_calls": 0,
            "tts_mode": "",
            "loudness": None,
            "voice_anchor": None,
        }
        self._reset_state(music_mood)
        text = str(text or "")

        provider_name = self._provider_name(tts_provider)
        elevenlabs_config = (
            self._elevenlabs_config() if provider_name == "elevenlabs" else None
        )
        if required_tts_model:
            expected_model = self._provider_model(
                provider_name, tts_config, elevenlabs_config
            )
            if expected_model != required_tts_model:
                raise ValueError(
                    f"Expected TTS model {required_tts_model} for {provider_name}, "
                    f"got {expected_model or 'no model'}"
                )
            if provider_name == "openrouter" and not openrouter_keys().has_keys:
                raise RuntimeError("OPENROUTER_API_KEY is required for Fish Audio narration")
            if provider_name == "elevenlabs" and not elevenlabs_key():
                raise RuntimeError("ELEVENLABS_API_KEY is required for ElevenLabs narration")

        target_dir = Path(output_dir or Path(self.config.assets_dir) / "temp")
        target_dir.mkdir(parents=True, exist_ok=True)

        anchor = self._resolve_anchor(audio_prompt_path, tts_config, provider_name)
        if anchor is None:
            # First run on a fresh checkout: mint the anchor once, with the
            # same provider/model, and pin it for every call in this run.
            anchor = self._mint_voice_anchor(
                tts_config, required_tts_model, provider_name
            )
        self._voice_anchor = anchor
        if provider_name == "openrouter":
            tts_config = _config_with_anchor(tts_config, anchor)
        stages["voice_anchor"] = anchor.audio_path if anchor else None

        target_lufs = _resolve_target_loudness(self.config)
        true_peak_db = _resolve_float(
            self.config, "true_peak_db", DEFAULT_TRUE_PEAK_DB
        )
        lra = _resolve_float(self.config, "loudness_range", DEFAULT_LRA)
        music_gain_db = _resolve_float(
            self.config, "master_music_gain_db", DEFAULT_MUSIC_GAIN_DB
        )
        sfx_gain_db = _resolve_float(
            self.config, "master_sfx_gain_db", DEFAULT_SFX_GAIN_DB
        )
        alignment_model = self._alignment_model()

        cache_key = audio_cache_key(
            text,
            archetype_name,
            self.config,
            music_mood,
            audio_prompt_path,
            model_override=required_tts_model,
            performance_plan=performance_plan,
            tts_config=tts_config,
            tts_provider_override=provider_name,
            elevenlabs_config=elevenlabs_config,
            voice_anchor_path=anchor.audio_path if anchor else None,
            target_loudness=target_lufs,
            alignment_model=alignment_model,
            music_gain_db=music_gain_db,
            sfx_gain_db=sfx_gain_db,
        )
        cache_root = Path(
            getattr(self.config, "cache_dir", Path(self.config.assets_dir) / "cache")
        )
        cache_path = cache_root / "audio" / f"{cache_key}.wav"
        if getattr(self.config, "cache_enabled", True):
            cached = self._try_reuse_audio_cache(
                cache_path,
                target_dir,
                duration,
                stages,
                required_tts_model,
                provider_name,
            )
            if cached is not None:
                return cached

        # Step 1: TTS Generation (one voice)
        audio_path = None
        if self.enable_tts:
            audio_path, duration = self._generate_tts(
                text,
                archetype_name,
                duration,
                audio_prompt_path,
                target_dir,
                performance_plan=performance_plan,
                required_tts_model=required_tts_model,
                tts_config=tts_config,
                tts_provider=provider_name,
                elevenlabs_config=elevenlabs_config,
            )
            stages["tts"] = audio_path is not None
            stages.update(self._tts_metadata)
            stages["tts_calls"] = self._tts_calls
            stages["tts_mode"] = self._tts_mode

        if not audio_path:
            return None, duration, stages

        plan = self._plan_for(performance_plan, text)

        # Step 2: measured timing (alignment + drift) on the finished narration
        self._apply_measured_timing(
            audio_path,
            plan,
            duration,
            stages,
            cache_dir=cache_root / "audio",
            model_size=alignment_model,
        )

        # Step 3: one final master (voice chain + ducking + two-pass loudnorm)
        master_path, loudness, music_used, sfx_used = self._build_master(
            audio_path,
            archetype_name,
            duration,
            target_dir,
            cache_key[:16],
            target_lufs=target_lufs,
            true_peak_db=true_peak_db,
            lra=lra,
            music_gain_db=music_gain_db,
            sfx_gain_db=sfx_gain_db,
        )
        audio_path = master_path
        self._loudness = loudness
        stages["processing"] = self.enable_processing or loudness is not None
        stages["sfx"] = bool(self.enable_sfx and sfx_used)
        stages["music"] = bool(self.enable_music and music_used)
        stages["loudness"] = asdict(loudness) if loudness is not None else None

        duration = _read_audio_duration(audio_path, duration)

        if getattr(self.config, "cache_enabled", True):
            self._write_cache_entry(cache_path, audio_path, duration, stages)
        return audio_path, duration, stages

    def _try_reuse_audio_cache(
        self,
        cache_path: Path,
        target_dir: Path,
        duration: float,
        stages: Dict[str, Any],
        required_tts_model: str | None,
        provider_name: str = "",
    ) -> Tuple[str, float, Dict[str, Any]] | None:
        """Reuse a complete cache entry; ignore partial or poisoned files."""
        lock_path = audio_cache_lock_path(cache_path)
        try:
            with FileLock(str(lock_path), timeout=AUDIO_CACHE_LOCK_TIMEOUT_SECONDS):
                if not is_audio_cache_entry_valid(cache_path):
                    return None
                return self._reuse_cached_audio(
                    cache_path,
                    target_dir,
                    duration,
                    stages,
                    required_tts_model,
                    provider_name,
                )
        except Exception as error:  # noqa: BLE001 - fall through to a fresh render
            print(f"      Audio cache read warning: {error}")
            return None

    # -- state -------------------------------------------------------------

    def _reset_state(self, music_mood: str) -> None:
        self._tts_metadata = {
            "tts_provider": "",
            "tts_model": "",
            "fallback_used": False,
        }
        self._audio_timeline = None
        self._alignment = None
        self._drift = None
        self._loudness = None
        self._tts_calls = 0
        self._tts_mode = ""
        self._spoken_script = ""
        self._narration_measured = False
        self._voice_anchor = None
        self._anchor_mint_attempted = False
        self._music_mood = music_mood

    def _alignment_model(self) -> str:
        return str(
            getattr(self.config, "alignment_model", None)
            or os.getenv("PLOTFLICKS_ALIGNMENT_MODEL", DEFAULT_ALIGNMENT_MODEL)
            or DEFAULT_ALIGNMENT_MODEL
        )

    def _drift_threshold(self) -> float:
        return _resolve_float(
            self.config, "voice_drift_threshold", DEFAULT_DRIFT_THRESHOLD
        )

    def _plan_for(
        self, performance_plan: Optional[PerformancePlan], text: str
    ) -> PerformancePlan:
        if performance_plan is not None and performance_plan.segments:
            return performance_plan
        return build_performance_plan({}, text)

    def _resolve_anchor(
        self,
        audio_prompt_path: Optional[str],
        tts_config: OpenRouterTTSConfig | None,
        provider_name: str = "openrouter",
    ) -> VoiceAnchor | None:
        """Resolve the run's voice anchor once, and only from real files.

        ElevenLabs synthesises one continuous take from a fixed pre-made voice
        and cannot consume a reference clip, so it never borrows the
        OpenRouter/Fish anchor: comparing the two voices would fail drift QA
        for no reason, and the anchor must not be minted for it either.
        """
        if provider_name == "elevenlabs":
            return None
        for candidate in (
            getattr(tts_config, "reference_audio", "") if tts_config else "",
            audio_prompt_path or "",
            getattr(self.config, "voice_anchor_path", "") or "",
        ):
            if not candidate:
                continue
            try:
                if Path(candidate).expanduser().is_file():
                    return resolve_voice_anchor(
                        config_path=candidate,
                        provider=provider_name,
                        model=(tts_config.model if tts_config else ""),
                        reference_text=(tts_config.reference_text if tts_config else ""),
                    )
            except OSError:
                continue
        return resolve_voice_anchor(
            provider=provider_name,
            model=(tts_config.model if tts_config else ""),
            reference_text=(tts_config.reference_text if tts_config else ""),
        )

    def _provider_name(self, override: str | None = None) -> str:
        """The configured TTS provider, using the same defaults as synthesis."""
        if override:
            return str(override).strip().lower()
        configured = getattr(self.config, "tts_provider", None)
        if configured is None:
            return (
                "chatterbox" if getattr(self.config, "use_chatterbox", False) else "edge-tts"
            )
        return str(configured or "openrouter").strip().lower()

    def _elevenlabs_config(self) -> ElevenLabsTTSConfig:
        return ElevenLabsTTSConfig.from_env()

    def _provider_model(
        self,
        provider_name: str,
        tts_config: OpenRouterTTSConfig | None,
        elevenlabs_config: ElevenLabsTTSConfig | None = None,
    ) -> str:
        """The model the selected provider will actually request."""
        if provider_name == "openrouter":
            return (tts_config or OpenRouterTTSConfig.from_env()).model
        if provider_name == "elevenlabs":
            return (elevenlabs_config or self._elevenlabs_config()).model
        return ""

    def _should_mint_anchor(
        self, required_tts_model: str | None, provider_name: str | None = None
    ) -> bool:
        """True when a missing anchor may be minted for this run.

        Minting spends a real synthesis call and writes media, so it is
        limited to the OpenRouter/Fish provider with a usable key, and is
        never attempted for any other provider (ElevenLabs included).
        """
        provider_name = provider_name or self._provider_name()
        if self._anchor_mint_attempted:
            return False
        # required_tts_model pins the run to one provider; any other provider
        # cannot mint an anchor for it.
        if required_tts_model and provider_name != "openrouter":
            return False
        if provider_name != "openrouter":
            return False
        return bool(openrouter_keys().has_keys)

    def _anchor_mint_config(
        self, tts_config: OpenRouterTTSConfig | None
    ) -> OpenRouterTTSConfig:
        """Provider config for the mint request: never self-referencing."""
        base = tts_config or OpenRouterTTSConfig.from_env()
        if not base.reference_audio:
            return base
        return replace(base, reference_audio="", reference_text="")

    def _mint_voice_anchor(
        self,
        tts_config: OpenRouterTTSConfig | None,
        required_tts_model: str | None,
        provider_name: str | None = None,
    ) -> VoiceAnchor | None:
        """Synthesise ``<assets>/audio/voice_anchor.wav`` once, then pin it.

        The anchor is media, so it may be absent on a fresh checkout. It is
        minted with the run's own provider/model, written atomically at
        44.1 kHz 16-bit mono, and its transcript is stored beside it: the
        reference clip is what stops the provider re-rolling the voice
        (~0.96 same-voice similarity with a reference vs ~0.71 without).
        Every failure is logged and the run simply continues without an anchor.
        """
        if not self._should_mint_anchor(required_tts_model, provider_name):
            return None
        self._anchor_mint_attempted = True
        try:
            audio_dir = Path(self.config.assets_dir) / "audio"
            audio_dir.mkdir(parents=True, exist_ok=True)
            anchor_wav = audio_dir / "voice_anchor.wav"
            anchor_txt = audio_dir / "voice_anchor.txt"
            config = self._anchor_mint_config(tts_config)
            provider = OpenRouterTTSProvider(
                api_key=openrouter_keys().current(),
                config=config,
            )
            with tempfile.TemporaryDirectory(
                prefix=".voice_anchor_", dir=str(audio_dir)
            ) as work:
                scratch = Path(work)
                result = provider.synthesize(VOICE_ANCHOR_TEXT, scratch / "anchor")
                self._require_audio(result.path, "voice anchor")
                converted = convert_to_wav(
                    result.path,
                    scratch / "voice_anchor.wav",
                    sample_rate=VOICE_ANCHOR_SAMPLE_RATE,
                    channels=1,
                )
                # Temp file + os.replace: a half-written anchor can never be
                # picked up by the next run.
                os.replace(converted, anchor_wav)
                transcript = scratch / "voice_anchor.txt"
                transcript.write_text(VOICE_ANCHOR_TEXT + "\n", encoding="utf-8")
                os.replace(transcript, anchor_txt)
            print(f"      Minted the voice anchor at {anchor_wav}")
            return VoiceAnchor(
                audio_path=str(anchor_wav),
                reference_text=VOICE_ANCHOR_TEXT,
                provider="openrouter",
                model=getattr(config, "model", ""),
            )
        except Exception as error:  # noqa: BLE001 - minting must never break a run
            print(f"      Voice anchor minting warning: {error}")
            return None

    # -- cache -------------------------------------------------------------

    def _reuse_cached_audio(
        self,
        cache_path: Path,
        target_dir: Path,
        duration: float,
        stages: Dict[str, Any],
        required_tts_model: str | None,
        provider_name: str = "",
    ) -> Tuple[str, float, Dict[str, Any]]:
        destination = target_dir / cache_path.name
        if destination.resolve() != cache_path.resolve():
            shutil.copy2(cache_path, destination)
        cached_duration = _read_audio_duration(cache_path, duration)
        try:
            cached_duration = float(
                json.loads(
                    cache_path.with_suffix(".json").read_text(encoding="utf-8")
                )["duration_seconds"]
            )
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
            pass

        stages.update(
            {
                "tts": True,
                "processing": True,
                "sfx": bool(getattr(self, "enable_sfx", True)),
                "music": bool(getattr(self, "enable_music", True)),
                "cache_hit": True,
                "tts_provider": provider_name if required_tts_model else "",
                "tts_model": required_tts_model or "",
            }
        )
        try:
            cached_timeline = json.loads(
                cache_path.with_suffix(".timeline.json").read_text(encoding="utf-8")
            )
            self._audio_timeline = AudioTimeline.from_dict(cached_timeline)
            stages["audio_timeline"] = cached_timeline
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            pass

        try:
            meta = json.loads(
                cache_path.with_suffix(".meta.json").read_text(encoding="utf-8")
            )
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            meta = {}
        if isinstance(meta, dict):
            for key in (
                "alignment",
                "alignment_method",
                "script_ratio",
                "drift",
                "tts_calls",
                "tts_mode",
                "loudness",
                "tts_provider",
                "tts_model",
                "fallback_used",
            ):
                if key in meta and meta[key] is not None:
                    stages[key] = meta[key]
        return str(destination), cached_duration, stages

    def _write_cache_entry(
        self,
        cache_path: Path,
        audio_path: str,
        duration: float,
        stages: Dict[str, Any],
    ) -> None:
        meta = {
            key: stages.get(key)
            for key in (
                "alignment",
                "alignment_method",
                "script_ratio",
                "drift",
                "tts_calls",
                "tts_mode",
                "loudness",
                "tts_provider",
                "tts_model",
                "fallback_used",
            )
        }
        try:
            commit_audio_cache_entry(
                cache_path,
                audio_path,
                duration,
                timeline=self._audio_timeline,
                meta=meta,
            )
        except Exception as error:  # noqa: BLE001 - a cache miss must not fail a run
            print(f"      Audio cache warning: {error}")

    # -- TTS ---------------------------------------------------------------

    def _generate_tts(
        self,
        text: str,
        archetype_name: str,
        duration: float,
        audio_prompt_path: Optional[str],
        output_dir: Path,
        performance_plan: Optional[PerformancePlan] = None,
        required_tts_model: str | None = None,
        tts_config: OpenRouterTTSConfig | None = None,
        tts_provider: str | None = None,
        elevenlabs_config: ElevenLabsTTSConfig | None = None,
    ) -> Tuple[Optional[str], float]:
        """Synthesize the narration with one pinned voice.

        The default is a single API call for the whole script, which is the
        only reliable way to get one consistent timbre (the provider re-rolls
        the voice on every request). Per-segment synthesis with the same
        anchor is kept only as a fallback when that call fails — except for
        ElevenLabs, which always makes exactly one whole-script request and
        raises on failure instead of spending more credits elsewhere.
        """
        use_chatterbox = getattr(self.config, "use_chatterbox", False)
        out_dir = output_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        suffix = audio_cache_key(
            text,
            archetype_name,
            self.config,
            self._music_mood,
            audio_prompt_path,
            model_override=required_tts_model,
            performance_plan=performance_plan,
            tts_config=tts_config,
            tts_provider_override=tts_provider,
            elevenlabs_config=elevenlabs_config,
            voice_anchor_path=self._voice_anchor.audio_path if self._voice_anchor else None,
            target_loudness=_resolve_target_loudness(self.config),
            alignment_model=self._alignment_model(),
            music_gain_db=_resolve_float(
                self.config, "master_music_gain_db", DEFAULT_MUSIC_GAIN_DB
            ),
            sfx_gain_db=_resolve_float(
                self.config, "master_sfx_gain_db", DEFAULT_SFX_GAIN_DB
            ),
        )[:16]

        provider_name = self._provider_name(tts_provider)
        if provider_name == "elevenlabs":
            return self._synthesize_elevenlabs(
                text,
                out_dir,
                suffix,
                elevenlabs_config or self._elevenlabs_config(),
            )
        attempted_openrouter = False
        if provider_name == "openrouter" and openrouter_keys().has_keys:
            attempted_openrouter = True
            tts_config = tts_config or OpenRouterTTSConfig.from_env()
            provider = OpenRouterTTSProvider(
                api_key=openrouter_keys().current(),
                config=tts_config,
            )
            narration, error = self._synthesize_openrouter(
                provider,
                text,
                performance_plan,
                out_dir,
                suffix,
            )
            if narration:
                return narration, self._narration_duration(narration, duration)
            if required_tts_model:
                raise RuntimeError("Fish Audio narration failed") from error
            print(f"      OpenRouter Fish Audio TTS failed ({error}); trying local fallback")

        elif required_tts_model:
            raise RuntimeError("OPENROUTER_API_KEY is required for Fish Audio narration")

        if provider_name == "chatterbox":
            from pipeline.chatterbox_audio_generator import (
                generate_enhanced_chatterbox_audio,
            )

            output_path = str(out_dir / f"chatterbox_{suffix}.wav")
            try:
                duration = generate_enhanced_chatterbox_audio(
                    text, archetype_name, output_path,
                    audio_prompt_path=audio_prompt_path,
                    apply_processing=False,
                )
                self._tts_metadata = {
                    "tts_provider": "chatterbox",
                    "tts_model": "",
                    "fallback_used": attempted_openrouter,
                }
                self._tts_calls += 1
                self._tts_mode = "single"
                self._spoken_script = str(text or "").strip()
                return self._canonical_narration(output_path, out_dir, suffix), duration
            except Exception as e:
                print(f"      Chatterbox TTS failed: {e}, falling back to edge-tts")

        # Edge-TTS fallback
        output_path = str(out_dir / f"edgetts_{suffix}.mp3")
        try:
            duration = generate_enhanced_audio(
                text, archetype_name, output_path, apply_processing=False
            )
            self._tts_metadata = {
                "tts_provider": "edge-tts",
                "tts_model": "",
                "fallback_used": attempted_openrouter or provider_name == "openrouter",
            }
            self._tts_calls += 1
            self._tts_mode = "single"
            self._spoken_script = str(text or "").strip()
            return self._canonical_narration(output_path, out_dir, suffix), duration
        except Exception as e:
            print(f"      edge-TTS also failed: {e}")
            # Edge-TTS is a network service and can reject requests even when
            # the story and renderer are healthy. If the operator enabled the
            # fallback, use the local Chatterbox model after Edge fails. The
            # explicit ``use_chatterbox`` legacy route is kept separate so an
            # existing provider-selection test/config cannot silently change.
            if (
                provider_name == "openrouter"
                and not use_chatterbox
                and getattr(self.config, "chatterbox_fallback", False)
            ):
                try:
                    from pipeline.chatterbox_audio_generator import (
                        generate_enhanced_chatterbox_audio,
                    )

                    chatterbox_path = str(out_dir / f"chatterbox_fallback_{suffix}.wav")
                    chatterbox_duration = generate_enhanced_chatterbox_audio(
                        text,
                        archetype_name,
                        chatterbox_path,
                        audio_prompt_path=audio_prompt_path,
                        apply_processing=False,
                    )
                    self._tts_metadata = {
                        "tts_provider": "chatterbox",
                        "tts_model": "local",
                        "fallback_used": True,
                    }
                    self._tts_calls += 1
                    self._tts_mode = "single"
                    self._spoken_script = str(text or "").strip()
                    return self._canonical_narration(chatterbox_path, out_dir, suffix), chatterbox_duration
                except Exception as chatterbox_error:
                    print(f"      Chatterbox fallback also failed: {chatterbox_error}")
            return None, 0.0

    def _synthesize_elevenlabs(
        self,
        text: str,
        output_dir: Path,
        suffix: str,
        config: ElevenLabsTTSConfig,
    ) -> Tuple[Optional[str], float]:
        """One paid request for the whole script; a failure is raised, not retried.

        The provider's shared cache makes a re-render (even ``--force``) reuse
        the same narration instead of paying for it twice.
        """
        spoken = str(text or "").strip()
        if not spoken:
            raise RuntimeError("Narration script is empty")
        cache_dir = resolve_cache_dir()
        provider = ElevenLabsTTSProvider(
            api_key=elevenlabs_key(),
            config=config,
            cache_dir=cache_dir,
        )
        result = provider.synthesize(spoken, output_dir / f"elevenlabs_{suffix}")
        self._require_audio(result.path, "ElevenLabs narration")
        self._tts_calls += 1
        self._tts_mode = "single"
        self._tts_metadata = {
            "tts_provider": "elevenlabs",
            "tts_model": result.model or config.model,
            "fallback_used": False,
        }
        self._spoken_script = spoken
        narration = self._canonical_narration(result.path, output_dir, suffix)
        return narration, self._narration_duration(narration, 0.0)

    def _synthesize_openrouter(
        self,
        provider: OpenRouterTTSProvider,
        text: str,
        performance_plan: Optional[PerformancePlan],
        output_dir: Path,
        suffix: str,
    ) -> Tuple[Optional[str], Optional[Exception]]:
        """One call for the whole script; per-segment only if that fails."""
        spoken = str(text or "").strip()
        if not spoken:
            return None, ValueError("Narration script is empty")

        single_error: Exception | None = None
        single_output = output_dir / f"openrouter_{suffix}_single"
        self._tts_calls += 1
        try:
            result = provider.synthesize(spoken, single_output)
            self._require_audio(result.path, "single narration")
            narration = self._canonical_narration(result.path, output_dir, suffix)
            self._tts_metadata = {
                "tts_provider": result.provider or "openrouter",
                "tts_model": result.model or getattr(provider.config, "model", ""),
                "fallback_used": False,
            }
            self._tts_mode = "single"
            self._spoken_script = spoken
            return narration, None
        except Exception as error:  # noqa: BLE001 - the fallback is deliberate
            single_error = error

        print(
            f"      Single-call narration failed ({single_error}); "
            "retrying per segment with the same voice anchor"
        )
        plan = self._plan_for(performance_plan, spoken)
        try:
            narration = self._synthesize_segmented(provider, plan, output_dir, suffix)
        except Exception as error:  # noqa: BLE001 - caller decides next provider
            return None, error
        self._tts_metadata = {
            "tts_provider": "openrouter",
            "tts_model": getattr(provider.config, "model", ""),
            "fallback_used": True,
        }
        self._tts_mode = "segmented"
        self._spoken_script = " ".join(
            segment.text for segment in plan.segments
        ).strip()
        return narration, None

    def _synthesize_segmented(
        self,
        provider: OpenRouterTTSProvider,
        plan: PerformancePlan,
        output_dir: Path,
        suffix: str,
    ) -> str:
        """Fallback: one call per beat, every call carrying the same anchor."""
        if not plan.segments:
            plan = self._plan_for(None, self._spoken_script)

        paths: dict[str, str] = {}
        durations: dict[str, float] = {}
        for index, segment in enumerate(plan.segments):
            target = output_dir / f"openrouter_{suffix}_{index + 1:02d}"
            self._tts_calls += 1
            result = provider.synthesize(segment.cue_text(), target)
            self._require_audio(result.path, f"segment {segment.segment_id}")
            paths[segment.segment_id] = str(result.path)
            durations[segment.segment_id] = float(result.duration_seconds)

        stitched = self._stitch_segments(
            list(paths.values()),
            output_dir / f"openrouter_{suffix}_stitched.wav",
            plan=plan,
            durations=durations,
        )
        return self._canonical_narration(stitched, output_dir, suffix)

    def _stitch_segments(
        self,
        segment_paths: Sequence[str],
        destination: Path,
        plan: PerformancePlan | None = None,
        durations: dict[str, float] | None = None,
    ) -> str:
        """Level-match and crossfade segment audio into one continuous file."""
        if not segment_paths:
            raise RuntimeError("Segmented narration has no audio files")
        if len(segment_paths) == 1:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(segment_paths[0], destination)
            return str(destination)

        try:
            from pydub import AudioSegment

            levels = []
            for path in segment_paths:
                audio = AudioSegment.from_file(path)
                if audio.dBFS > float("-inf"):
                    levels.append(audio.dBFS)
            target_dbfs = sorted(levels)[len(levels) // 2] if levels else 0.0

            combined: AudioSegment | None = None
            for path in segment_paths:
                audio = AudioSegment.from_file(path)
                if levels and audio.dBFS > float("-inf"):
                    audio = audio.apply_gain(target_dbfs - audio.dBFS)
                if combined is None:
                    combined = audio
                else:
                    overlap = min(SEGMENT_CROSSFADE_MS, len(combined) // 2, len(audio) // 2)
                    combined = combined.append(audio, crossfade=max(1, overlap))
            if combined is None or len(combined) <= 0:
                raise RuntimeError("Stitched narration is empty")
            combined.export(destination, format="wav")
            return str(destination)
        except Exception as error:  # noqa: BLE001 - ffmpeg concat is the backup
            print(f"      Segment crossfade warning ({error}); using concat pauses")
            if plan is None:
                raise
            return str(
                compose_segment_audio(
                    {segment.segment_id: path for segment, path in zip(plan.segments, segment_paths)},
                    plan,
                    destination,
                )
            )

    def _require_audio(self, path: str | Path, label: str) -> None:
        candidate = Path(path)
        if not candidate.is_file() or candidate.stat().st_size <= 0:
            raise RuntimeError(f"TTS returned no audio for the {label}: {candidate}")

    def _canonical_narration(
        self, source: str | Path, output_dir: Path, suffix: str
    ) -> str:
        """Guarantee a 48 kHz WAV for everything downstream of TTS."""
        target = output_dir / f"narration_{suffix}.wav"
        try:
            if Path(source).resolve() == target.resolve():
                self._narration_measured = True
                return str(target)
            converted = convert_to_wav(source, target)
            self._narration_measured = True
            return converted
        except Exception as error:  # noqa: BLE001 - never lose the audio path
            print(f"      Narration conversion warning: {error}")
            self._narration_measured = False
            return str(source)

    def _narration_duration(self, audio_path: str, fallback: float) -> float:
        measured = _read_audio_duration(audio_path, 0.0)
        if measured > 0.0:
            return measured
        return max(0.0, float(fallback or 0.0))

    # -- measured timing ---------------------------------------------------

    def _apply_measured_timing(
        self,
        audio_path: str,
        plan: PerformancePlan,
        duration: float,
        stages: Dict[str, Any],
        cache_dir: Path,
        model_size: str,
    ) -> None:
        """Align the finished narration and publish a measured timeline."""
        spoken = self._spoken_script or " ".join(
            segment.text for segment in plan.segments
        )
        alignment = self._measure_alignment(
            audio_path, plan, spoken, duration, cache_dir, model_size
        )
        self._alignment = alignment
        try:
            timeline = build_measured_timeline(plan, alignment, duration)
        except ValueError as error:
            print(f"      Measured timeline warning: {error}")
            timeline = None
        self._audio_timeline = timeline
        if timeline is not None:
            stages["audio_timeline"] = timeline.to_dict()
        stages["alignment"] = alignment.to_dict()
        stages["alignment_method"] = alignment.method
        stages["script_ratio"] = float(alignment.script_ratio)

        drift = self._measure_drift(audio_path, timeline, cache_dir)
        self._drift = drift
        stages["drift"] = drift.to_dict() if drift is not None else None
        if drift is not None and not drift.passed:
            print(
                "      WARNING: voice drift - worst speaker similarity "
                f"{drift.min_similarity:.2f} is below the {drift.threshold:.2f} "
                f"threshold across {drift.window_count} narration slice(s)"
            )

    def _measure_alignment(
        self,
        audio_path: str,
        plan: PerformancePlan,
        spoken: str,
        duration: float,
        cache_dir: Path,
        model_size: str,
    ) -> WordAlignment:
        if self._narration_measured:
            try:
                return align_narration(
                    audio_path,
                    spoken,
                    cache_dir=cache_dir,
                    model_size=model_size,
                )
            except Exception as error:  # noqa: BLE001 - fall back to estimated
                print(f"      Alignment warning: {error}")

        texts = [segment.text for segment in plan.segments]
        spans = _proportional_spans(texts, duration)
        rows = [
            ({"start": start, "end": end}, text)
            for (start, end), text in zip(spans, texts)
        ]
        return align_from_timeline(rows, spoken, duration)

    def _measure_drift(
        self,
        audio_path: str,
        timeline: AudioTimeline | None,
        cache_dir: Path,
    ) -> DriftReport | None:
        """Measure timbre drift across the per-segment slices of one video.

        Two things are measured. The primary number is the speaker similarity
        between the WHOLE narration and the voice anchor, which is the
        apples-to-apples comparison: two recordings of the same voice score
        0.96 when reference-locked and 0.71 when the voice re-rolled. The
        secondary number is the similarity between adjacent slices of the
        narration, which catches a voice that changes INSIDE one call because
        the provider chunked the input.
        """
        threshold = self._drift_threshold()
        anchor = self._voice_anchor
        if anchor is not None and anchor.audio_path:
            try:
                from pipeline.audio.voice_lock import speaker_similarity

                similarity = speaker_similarity(audio_path, anchor.audio_path)
                if similarity > 0.0:
                    return DriftReport(
                        score=similarity,
                        max_distance=similarity,
                        mean_distance=similarity,
                        window_count=1,
                        threshold=threshold,
                        anchor_path=anchor.audio_path,
                        method="speaker-embedding-anchor",
                        details=(
                            "whole narration compared against the voice anchor",
                        ),
                    )
            except Exception as error:  # noqa: BLE001 - report-only stage
                print(f"      Voice drift warning: {error}")
        if timeline is None or len(timeline.segments) < 2:
            return None
        try:
            slices = self._segment_slices(audio_path, timeline, cache_dir)
        except Exception as error:  # noqa: BLE001 - measurement must not break a run
            print(f"      Voice drift warning: {error}")
            return None
        if len(slices) < 2:
            return None
        try:
            return measure_segment_drift(slices, threshold=threshold)
        except Exception as error:  # noqa: BLE001 - report-only stage
            print(f"      Voice drift warning: {error}")
            return None

    def _segment_slices(
        self, audio_path: str, timeline: AudioTimeline, cache_dir: Path
    ) -> list[str]:
        from pydub import AudioSegment

        audio = AudioSegment.from_file(audio_path)
        slice_dir = cache_dir / "drift"
        slice_dir.mkdir(parents=True, exist_ok=True)
        paths: list[str] = []
        for index, segment in enumerate(timeline.segments):
            start = max(0, int(round(segment.start * 1000)))
            end = min(len(audio), int(round(segment.end * 1000)))
            if end - start < 120:
                continue
            output = slice_dir / f"drift_{index + 1:02d}.wav"
            audio[start:end].export(output, format="wav")
            paths.append(str(output))
        return paths

    # -- final master ------------------------------------------------------

    def _build_master(
        self,
        voice_path: str,
        archetype_name: str,
        duration: float,
        output_dir: Path,
        suffix: str,
        *,
        target_lufs: float,
        true_peak_db: float,
        lra: float,
        music_gain_db: float,
        sfx_gain_db: float,
    ) -> Tuple[str, mixdown.LoudnessMeasurement | None, bool, bool]:
        """Mix and normalise exactly once, at the end of the chain."""
        music_stem = (
            self._music_stem(archetype_name, duration, output_dir, suffix)
            if self.enable_music
            else None
        )
        sfx_stem = (
            self._sfx_stem(archetype_name, duration, output_dir, suffix)
            if self.enable_sfx
            else None
        )
        master_path = output_dir / f"master_{suffix}.wav"
        try:
            result = mixdown.mix_master(
                voice_path,
                master_path,
                music=music_stem,
                sfx=sfx_stem,
                target_lufs=target_lufs,
                true_peak_db=true_peak_db,
                lra=lra,
                music_gain_db=music_gain_db,
                sfx_gain_db=sfx_gain_db,
            )
            return result.path, result.loudness, music_stem is not None, sfx_stem is not None
        except Exception as error:  # noqa: BLE001 - keep the narration usable
            print(f"      Master mix failed ({error}); using the legacy audio chain")

        path = voice_path
        if self.enable_processing:
            path = self._process_audio(path, duration)
        if self.enable_sfx:
            path = self._add_sfx(path, archetype_name, duration)
        if self.enable_music:
            path = self._add_music(path, archetype_name, duration)
        return path, self._safe_measure(path), self.enable_music, self.enable_sfx

    def _safe_measure(self, path: str) -> mixdown.LoudnessMeasurement | None:
        try:
            if Path(path).is_file():
                return mixdown.measure_loudness(path)
        except Exception as error:  # noqa: BLE001 - reporting only
            print(f"      Loudness measurement warning: {error}")
        return None

    def _music_stem(
        self, archetype_name: str, duration: float, output_dir: Path, suffix: str
    ) -> Optional[str]:
        """Build a duckable music bed; the final mix owns the loudness."""
        try:
            mixer = BackgroundMusicMixer()
            source = mixer.provide_bed(
                duration, self._music_mood, str(output_dir / f"music_source_{suffix}.wav")
            )
            if source is None:
                return None
            bed = output_dir / f"music_bed_{suffix}.wav"
            return mixdown.build_music_bed(
                source,
                bed,
                duration,
                fade_in=getattr(self.config, "music_fade_in", 0.5),
                fade_out=getattr(self.config, "music_fade_out", 1.2),
                gain_db=MUSIC_BED_GAIN_DB,
            )
        except Exception as error:  # noqa: BLE001 - music is optional
            print(f"      Background music warning: {error}")
            return None

    def _sfx_stem(
        self, archetype_name: str, duration: float, output_dir: Path, suffix: str
    ) -> Optional[str]:
        """Render SFX onto silence so the master can limit them separately."""
        try:
            silence = _write_silent_wav(
                output_dir / f"sfx_silence_{suffix}.wav", duration
            )
            stem = str(output_dir / f"sfx_stem_{suffix}.wav")
            result = mix_audio_for_video(
                silence,
                stem,
                duration,
                archetype_name=archetype_name,
            )
            if not result or not Path(result).is_file():
                return None
            if Path(result).resolve() == Path(silence).resolve():
                return None  # no SFX available, the mixer returned the input
            return str(result)
        except Exception as error:  # noqa: BLE001 - SFX is optional
            print(f"      SFX mixing warning: {error}")
            return None

    # -- legacy chain (only used when the master mix cannot run) -----------

    def _process_audio(self, input_path: str, duration: float) -> str:
        """Apply post-processing (normalization, EQ, compression)."""
        output_path = str(
            Path(input_path).parent / f"{Path(input_path).stem}_processed.wav"
        )

        try:
            from pipeline.chatterbox_audio_generator import apply_audio_post_processing
            result = apply_audio_post_processing(input_path, output_path)
            if result and os.path.exists(result):
                return result
        except Exception as e:
            print(f"      Audio processing warning: {e}")
        shutil.copy2(input_path, output_path)
        return output_path

    def _add_sfx(self, voiceover_path: str, archetype_name: str, total_duration: float) -> str:
        """Add start impact, tension riser, and reveal hit SFX."""
        output_path = str(
            Path(voiceover_path).parent / f"{Path(voiceover_path).stem}_with_sfx.wav"
        )

        try:
            result = mix_audio_for_video(
                voiceover_path,
                output_path,
                total_duration,
                archetype_name=archetype_name,
            )
            if result and os.path.exists(result):
                return result
        except Exception as e:
            print(f"      SFX mixing warning: {e}")
        shutil.copy2(voiceover_path, output_path)
        return voiceover_path

    def _add_music(
        self, voiceover_path: str, archetype: str, duration: float
    ) -> str:
        """Add background music with ducking during speech."""
        output_path = str(
            Path(voiceover_path).parent / f"{Path(voiceover_path).stem}_with_music.wav"
        )

        try:
            result = add_background_music(
                voiceover_path,
                output_path,
                archetype,
                music_volume=getattr(self.config, "background_music_volume", 0.18),
                fade_in=getattr(self.config, "music_fade_in", 0.5),
                fade_out=getattr(self.config, "music_fade_out", 1.2),
                music_mood=self._music_mood,
            )
            if result and os.path.exists(result):
                return result
        except Exception as e:
            print(f"      Background music warning: {e}")
        shutil.copy2(voiceover_path, output_path)
        return voiceover_path


# Convenience function for single-call audio processing
def process_audio(
    text: str,
    archetype_name: str,
    duration: float,
    config: PipelineConfig = None,
    audio_prompt_path: Optional[str] = None,
    music_mood: str = "tense",
    output_dir: Optional[str] = None,
    performance_plan: Optional[PerformancePlan] = None,
    required_tts_model: str | None = None,
    tts_config: OpenRouterTTSConfig | None = None,
    tts_provider: str | None = None,
) -> Tuple[Optional[str], float, Dict[str, Any]]:
    """
    Process full audio pipeline in a single call.

    Args:
        text: Script text for TTS
        archetype_name: Story archetype for voice styling
        duration: Target video duration in seconds
        config: PipelineConfig class (uses defaults if None)
        audio_prompt_path: Optional reference audio for voice cloning
        music_mood: Mood for background music selection
        tts_provider: Explicit narration provider for this run

    Returns:
        (final_audio_path, actual_duration, stages_completed_dict)
    """
    processor = AudioProcessor(config)
    return processor.process(
        text,
        archetype_name,
        duration,
        audio_prompt_path,
        music_mood,
        output_dir,
        performance_plan=performance_plan,
        required_tts_model=required_tts_model,
        tts_config=tts_config,
        tts_provider=tts_provider,
    )


def audio_cache_lock_path(cache_wav_path: Path) -> Path:
    """Path to the file lock beside a cached ``{key}.wav`` (same pattern as ElevenLabs)."""
    return cache_wav_path.with_suffix(".lock")


def is_audio_cache_entry_valid(cache_path: Path) -> bool:
    """True only when WAV and duration sidecar are complete and readable."""
    try:
        if not cache_path.is_file() or cache_path.stat().st_size <= 0:
            return False
        sidecar = cache_path.with_suffix(".json")
        if not sidecar.is_file() or sidecar.stat().st_size <= 0:
            return False
        payload = json.loads(sidecar.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return False
        cached_duration = float(payload["duration_seconds"])
        if cached_duration <= 0.0:
            return False
        measured = _read_audio_duration(cache_path, 0.0)
        if measured <= 0.0:
            return False
        return True
    except (OSError, TypeError, ValueError, json.JSONDecodeError, KeyError):
        return False


def _atomic_copy_audio(src: str | Path, dst: Path) -> None:
    """Copy narration audio into the cache directory with temp-then-replace."""
    source = Path(src)
    destination = Path(dst)
    if not source.is_file() or source.stat().st_size <= 0:
        raise ValueError(f"Cannot cache missing or empty audio: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.part")
    try:
        shutil.copy2(source, partial)
        if partial.stat().st_size <= 0:
            raise RuntimeError(f"Audio cache copy produced no bytes for {source}")
        os.replace(partial, destination)
    except BaseException:
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    finally:
        try:
            if partial.exists():
                partial.unlink()
        except OSError:
            pass


def _discard_incomplete_audio_cache_entry(cache_path: Path) -> None:
    """Remove a partial cache publish so the next writer never reuses poisoned media."""
    for candidate in (
        cache_path,
        cache_path.with_suffix(".json"),
        cache_path.with_suffix(".timeline.json"),
        cache_path.with_suffix(".meta.json"),
    ):
        try:
            candidate.unlink(missing_ok=True)
        except OSError:
            pass


def commit_audio_cache_entry(
    cache_path: Path,
    audio_path: str | Path,
    duration: float,
    *,
    timeline: AudioTimeline | None = None,
    meta: Mapping[str, Any] | None = None,
) -> bool:
    """Publish WAV + JSON sidecars under a per-key lock. Returns True if this call wrote."""
    lock_path = audio_cache_lock_path(cache_path)
    with FileLock(str(lock_path), timeout=AUDIO_CACHE_LOCK_TIMEOUT_SECONDS):
        if is_audio_cache_entry_valid(cache_path):
            return False

        cache_path.parent.mkdir(parents=True, exist_ok=True)
        duration_seconds = _read_audio_duration(audio_path, duration)
        if duration_seconds <= 0.0:
            raise ValueError(f"Cannot cache audio with no duration: {audio_path}")

        try:
            _atomic_copy_audio(audio_path, cache_path)
            atomic_write_json(
                cache_path.with_suffix(".json"),
                {"duration_seconds": duration_seconds},
            )
            if timeline is not None:
                atomic_write_json(
                    cache_path.with_suffix(".timeline.json"),
                    timeline.to_dict(),
                )

            if meta is not None:
                atomic_write_json(cache_path.with_suffix(".meta.json"), dict(meta))
        except BaseException:
            _discard_incomplete_audio_cache_entry(cache_path)
            raise
        return True


def audio_cache_key(
    text: str,
    archetype_name: str,
    config: PipelineConfig,
    music_mood: str,
    audio_prompt_path: Optional[str] = None,
    *,
    model_override: str | None = None,
    performance_plan: PerformancePlan | None = None,
    tts_config: OpenRouterTTSConfig | None = None,
    tts_provider_override: str | None = None,
    elevenlabs_config: ElevenLabsTTSConfig | None = None,
    voice_anchor_path: str | None = None,
    target_loudness: float | None = None,
    alignment_model: str | None = None,
    music_gain_db: float | None = None,
    sfx_gain_db: float | None = None,
) -> str:
    """Build a stable key for all inputs that affect the final audio.

    Everything that changes the rendered master is named here, including the
    cache-format version, the resolved voice anchor (path + bytes), the
    loudness target, the mix gains and the alignment model. Entries written
    by the pre-voice-lock code therefore never match.
    """
    prompt_signature = None
    if audio_prompt_path:
        prompt = Path(audio_prompt_path)
        prompt_signature = file_hash(prompt) if prompt.exists() else str(prompt)

    anchor_signature = None
    if voice_anchor_path:
        anchor = Path(voice_anchor_path)
        anchor_signature = (
            f"{anchor}:{file_hash(anchor)}" if anchor.exists() else str(anchor)
        )

    resolved_loudness = _resolve_target_loudness(config, target_loudness)
    resolved_alignment = (
        alignment_model
        or getattr(config, "alignment_model", None)
        or os.getenv("PLOTFLICKS_ALIGNMENT_MODEL", DEFAULT_ALIGNMENT_MODEL)
    )
    resolved_music_gain = (
        music_gain_db
        if music_gain_db is not None
        else _resolve_float(config, "master_music_gain_db", DEFAULT_MUSIC_GAIN_DB)
    )
    resolved_sfx_gain = (
        sfx_gain_db
        if sfx_gain_db is not None
        else _resolve_float(config, "master_sfx_gain_db", DEFAULT_SFX_GAIN_DB)
    )

    return content_hash(
        AUDIO_CACHE_VERSION,
        text.strip(),
        archetype_name,
        music_mood,
        getattr(config, "use_chatterbox", False),
        tts_provider_override
        or getattr(
            config, "tts_provider", os.getenv("PLOTFLICKS_TTS_PROVIDER", "openrouter")
        ),
        model_override or os.getenv("OPENROUTER_TTS_MODEL", "fish-audio/s2.1-pro-free:free"),
        tts_config.voice if tts_config else os.getenv("OPENROUTER_TTS_VOICE", ""),
        tts_config.style_instruction if tts_config else "",
        tts_config.response_format if tts_config else os.getenv("OPENROUTER_TTS_RESPONSE_FORMAT", "mp3"),
        tts_config.reference_text if tts_config else "",
        tts_config.reference_audio if tts_config else "",
        elevenlabs_config.cache_signature() if elevenlabs_config else "",
        getattr(config, "tts_style_version", "natural-sync-v2"),
        os.getenv("PLOTFLICKS_TTS_VOICE", ""),
        os.getenv("PLOTFLICKS_TTS_RATE", ""),
        os.getenv("PLOTFLICKS_TTS_PITCH", ""),
        getattr(config, "audio_preset", "dramatic"),
        getattr(config, "background_music_volume", 0.18),
        getattr(config, "music_fade_in", 0.5),
        getattr(config, "music_fade_out", 1.2),
        prompt_signature,
        performance_plan.to_dict() if performance_plan else None,
        # voice-lock / measured-timing / mastering inputs
        "single-call-narration",
        anchor_signature,
        resolved_loudness,
        resolved_music_gain,
        resolved_sfx_gain,
        resolved_alignment,
        NARRATION_SAMPLE_RATE,
        MASTER_SAMPLE_RATE,
    )
