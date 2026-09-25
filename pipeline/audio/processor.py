"""
Unified Audio Processor for PlotFlicks Pipeline.

Combines all audio stages into a single pipeline:
1. TTS Generation (OpenRouter Fish Audio, explicit Chatterbox, or edge-tts)
2. Audio Post-Processing (normalization, EQ, compression)
3. SFX Mixing (impact, riser, reveal hit)
4. Background Music Ducking

Provides a simple interface: process_audio(text, archetype, duration)
Returns: (audio_path, duration, stages_completed)
"""
import os
import json
import shutil
import wave
from datetime import datetime
from pathlib import Path
from typing import Any, Optional, Tuple, Dict

from core.config import PipelineConfig
from pipeline.artifacts import content_hash, file_hash, atomic_write_json
from pipeline.audio.openrouter_tts import (
    OpenRouterTTSConfig,
    OpenRouterTTSProvider,
)
from pipeline.audio.timeline import (
    AudioTimeline,
    build_audio_timeline,
    compose_segment_audio,
)
from pipeline.performance_plan import PerformancePlan

from pipeline.audio_generator import generate_enhanced_audio
from pipeline.audio_sfx_mixer import mix_audio_for_video
from pipeline.background_music_mixer import add_background_music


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


class AudioProcessor:
    """
    Unified audio processing pipeline for PlotFlicks videos.

    Stages (all configurable via PipelineConfig):
    - TTS generation
    - Audio post-processing (normalization, EQ, compression)
    - SFX mixing (impact, riser, reveal hit)
    - Background music ducking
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
    ) -> Tuple[Optional[str], float, Dict[str, Any]]:
        """
        Process full audio pipeline.

        Args:
            text: Script text for TTS
            archetype_name: Story archetype for voice styling
            duration: Target video duration in seconds
            audio_prompt_path: Optional reference audio for voice cloning
            music_mood: Mood for background music selection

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
        }
        self._tts_metadata = {
            "tts_provider": "",
            "tts_model": "",
            "fallback_used": False,
        }
        self._audio_timeline = None
        self._music_mood = music_mood

        if required_tts_model:
            if str(getattr(self.config, "tts_provider", "openrouter")).lower() != "openrouter":
                raise RuntimeError("This run requires OpenRouter Fish Audio TTS")
            if not openrouter_keys().has_keys:
                raise RuntimeError("OPENROUTER_API_KEY is required for Fish Audio narration")
            tts_config = tts_config or OpenRouterTTSConfig.from_env()
            if tts_config.model != required_tts_model:
                raise ValueError(f"Expected TTS model {required_tts_model}, got {tts_config.model}")

        target_dir = Path(output_dir or Path(self.config.assets_dir) / "temp")
        target_dir.mkdir(parents=True, exist_ok=True)
        cache_key = audio_cache_key(
            text,
            archetype_name,
            self.config,
            music_mood,
            audio_prompt_path,
            model_override=required_tts_model,
            performance_plan=performance_plan,
            tts_config=tts_config,
        )
        cache_root = Path(
            getattr(self.config, "cache_dir", Path(self.config.assets_dir) / "cache")
        )
        cache_path = cache_root / "audio" / f"{cache_key}.wav"
        if getattr(self.config, "cache_enabled", True) and cache_path.exists():
            destination = target_dir / cache_path.name
            if destination.resolve() != cache_path.resolve():
                shutil.copy2(cache_path, destination)
            cached_duration = _read_audio_duration(cache_path, duration)
            duration_path = cache_path.with_suffix(".json")
            try:
                cached_duration = float(
                    json.loads(duration_path.read_text(encoding="utf-8"))[
                        "duration_seconds"
                    ]
                )
            except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
                pass
            stages.update({
                "tts": True,
                "processing": True,
                "sfx": True,
                "music": True,
                "cache_hit": True,
                "tts_provider": "openrouter" if required_tts_model else "",
                "tts_model": required_tts_model or "",
            })
            timeline_path = cache_path.with_suffix(".timeline.json")
            try:
                cached_timeline = json.loads(
                    timeline_path.read_text(encoding="utf-8")
                )
                self._audio_timeline = AudioTimeline.from_dict(cached_timeline)
                stages["audio_timeline"] = cached_timeline
            except (OSError, TypeError, ValueError, json.JSONDecodeError):
                pass
            return str(destination), cached_duration, stages

        # Step 1: TTS Generation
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
            )
            stages["tts"] = audio_path is not None
            stages.update(self._tts_metadata)
            if self._audio_timeline is not None:
                stages["audio_timeline"] = self._audio_timeline.to_dict()

        if not audio_path:
            return None, duration, stages

        # Step 2: Audio Post-Processing
        if self.enable_processing:
            audio_path = self._process_audio(audio_path, duration)
            stages["processing"] = audio_path is not None

        # Step 3: SFX Mixing
        if self.enable_sfx:
            audio_path = self._add_sfx(audio_path, archetype_name, duration)
            stages["sfx"] = True

        # Step 4: Background Music
        if self.enable_music:
            audio_path = self._add_music(audio_path, archetype_name, duration)
            stages["music"] = True

        if audio_path and getattr(self.config, "cache_enabled", True):
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            if not cache_path.exists():
                shutil.copy2(audio_path, cache_path)
                atomic_write_json(
                    cache_path.with_suffix(".json"),
                    {"duration_seconds": _read_audio_duration(audio_path, duration)},
                )
                if self._audio_timeline is not None:
                    atomic_write_json(
                        cache_path.with_suffix(".timeline.json"),
                        self._audio_timeline.to_dict(),
                    )
            duration = _read_audio_duration(audio_path, duration)
        return audio_path, duration, stages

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
    ) -> Tuple[Optional[str], float]:
        """Generate TTS audio and return (path, estimated_duration)."""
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
        )[:16]

        configured_provider = getattr(self.config, "tts_provider", None)
        if configured_provider is None:
            # Preserve legacy configs that only provided use_chatterbox while
            # keeping the current PipelineConfig default on Fish Audio.
            provider_name = "chatterbox" if use_chatterbox else "edge-tts"
        else:
            provider_name = str(configured_provider or "openrouter").strip().lower()
        if required_tts_model and provider_name != "openrouter":
            raise RuntimeError("This run requires OpenRouter Fish Audio TTS")
        attempted_openrouter = False
        if provider_name == "openrouter" and openrouter_keys().has_keys:
            attempted_openrouter = True
            tts_config = tts_config or OpenRouterTTSConfig.from_env()
            if performance_plan and performance_plan.segments:
                try:
                    return self._generate_segmented_openrouter_tts(
                        performance_plan,
                        tts_config,
                        out_dir,
                        suffix,
                    )
                except Exception as error:
                    if required_tts_model:
                        raise RuntimeError("Fish Audio segmented narration failed") from error
                    print("      Segmented Fish Audio TTS failed; trying one-track fallback")
            extension = "wav" if tts_config.response_format == "wav" else "mp3"
            output_path = str(out_dir / f"openrouter_{suffix}.{extension}")
            try:
                result = OpenRouterTTSProvider(
                    api_key=openrouter_keys().current(),
                    config=tts_config,
                ).synthesize(text, output_path)
                self._tts_metadata = {
                    "tts_provider": result.provider,
                    "tts_model": result.model,
                    "fallback_used": False,
                }
                return str(result.path), result.duration_seconds
            except Exception as error:
                if required_tts_model:
                    raise RuntimeError("Fish Audio narration failed") from error
                print("      OpenRouter Fish Audio TTS failed; trying local fallback")

        elif required_tts_model:
            raise RuntimeError("OPENROUTER_API_KEY is required for Fish Audio narration")

        if provider_name == "chatterbox":
            from pipeline.chatterbox_audio_generator import (
                generate_enhanced_chatterbox_audio,
            )

            output_path = str(
                out_dir / f"chatterbox_{suffix}.wav"
            )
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
                return output_path, duration
            except Exception as e:
                print(f"      Chatterbox TTS failed: {e}, falling back to edge-tts")

        # Edge-TTS fallback
        output_path = str(
                out_dir / f"edgetts_{suffix}.mp3"
        )
        try:
            duration = generate_enhanced_audio(
                text, archetype_name, output_path, apply_processing=False
            )
            self._tts_metadata = {
                "tts_provider": "edge-tts",
                "tts_model": "",
                "fallback_used": attempted_openrouter or provider_name == "openrouter",
            }
            return output_path, duration
        except Exception as e:
            print(f"      edge-TTS also failed: {e}")
            return None, 0.0

    def _generate_segmented_openrouter_tts(
        self,
        performance_plan: PerformancePlan,
        tts_config: OpenRouterTTSConfig,
        output_dir: Path,
        suffix: str,
    ) -> Tuple[str, float]:
        """Synthesize emotional beats separately so timing remains measurable."""
        key = openrouter_keys().current()
        provider = OpenRouterTTSProvider(api_key=key, config=tts_config)
        extension = "wav" if tts_config.response_format == "wav" else "mp3"
        paths: dict[str, Path] = {}
        durations: dict[str, float] = {}
        for index, segment in enumerate(performance_plan.segments):
            segment_path = output_dir / f"openrouter_{suffix}_{index + 1:02d}.{extension}"
            result = provider.synthesize(segment.cue_text(), segment_path)
            paths[segment.segment_id] = result.path
            durations[segment.segment_id] = result.duration_seconds

        self._audio_timeline = build_audio_timeline(
            performance_plan,
            durations,
            source_paths=paths,
        )
        combined_path = output_dir / f"openrouter_{suffix}_narration.wav"
        combined = compose_segment_audio(paths, performance_plan, combined_path)
        self._tts_metadata = {
            "tts_provider": "openrouter",
            "tts_model": tts_config.model,
            "fallback_used": False,
        }
        return str(combined), self._audio_timeline.duration_seconds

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
    )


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
) -> str:
    """Build a stable key for all inputs that affect the final audio."""
    prompt_signature = None
    if audio_prompt_path:
        prompt = Path(audio_prompt_path)
        prompt_signature = file_hash(prompt) if prompt.exists() else str(prompt)
    return content_hash(
        text.strip(),
        archetype_name,
        music_mood,
        getattr(config, "use_chatterbox", False),
        getattr(config, "tts_provider", os.getenv("PLOTFLICKS_TTS_PROVIDER", "openrouter")),
        model_override or os.getenv("OPENROUTER_TTS_MODEL", "fish-audio/s2.1-pro-free:free"),
        tts_config.voice if tts_config else os.getenv("OPENROUTER_TTS_VOICE", ""),
        tts_config.response_format if tts_config else os.getenv("OPENROUTER_TTS_RESPONSE_FORMAT", "mp3"),
        tts_config.reference_text if tts_config else "",
        tts_config.reference_audio if tts_config else "",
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
    )


def _read_audio_duration(path: str | Path, fallback: float) -> float:
    """Read a WAV duration without importing a heavyweight media decoder."""
    try:
        with wave.open(str(path), "rb") as source:
            rate = source.getframerate()
            return source.getnframes() / rate if rate else fallback
    except (OSError, EOFError, wave.Error):
        return fallback
