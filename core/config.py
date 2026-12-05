"""
Quality Configuration and Presets for the PlotFlicks Pipeline.
Centralized settings for encoding, effects, and processing.
"""
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List

from core.paths import output_root


_CONTENT_ROOT = Path(
    os.getenv("CONTENT_ROOT", str(output_root() / "Content"))
).expanduser()


@dataclass(frozen=True)
class VideoPreset:
    """Video encoding preset configuration."""
    name: str
    codec: str
    preset: str
    crf: int
    video_bitrate: str
    audio_codec: str
    audio_bitrate: str
    fps: int
    profile: str
    level: str
    pixel_format: str

    def get_ffmpeg_params(self, codec: str | None = None) -> List[str]:
        """Get FFmpeg parameters for this preset."""
        params = [
            '-profile:v', self.profile,
            '-level', self.level,
            '-pix_fmt', self.pixel_format,
            '-movflags', '+faststart',
        ]
        if codec == "h264_nvenc":
            params.extend(['-cq', str(self.crf)])
        else:
            params.extend(['-crf', str(self.crf)])
        return params


@dataclass(frozen=True)
class EffectsPreset:
    """Visual effects configuration."""
    name: str
    grain_intensity: int
    vignette_strength: float
    contrast_boost: float
    color_grade_intensity: float
    zoom_factor: float


@dataclass(frozen=True)
class AudioPreset:
    """Audio processing configuration."""
    name: str
    target_loudness: float  # LUFS
    compression_threshold: str
    compression_ratio: float
    highpass_freq: int


# Video quality presets
VIDEO_PRESETS: Dict[str, VideoPreset] = {
    "fast": VideoPreset(
        name="Fast",
        codec="libx264",
        preset="faster",
        crf=23,
        video_bitrate="4000k",
        audio_codec="aac",
        audio_bitrate="128k",
        fps=30,
        profile="main",
        level="4.0",
        pixel_format="yuv420p",
    ),
    "balanced": VideoPreset(
        name="Balanced",
        codec="libx264",
        preset="medium",
        crf=18,
        video_bitrate="8000k",
        audio_codec="aac",
        audio_bitrate="192k",
        fps=30,
        profile="high",
        level="4.2",
        pixel_format="yuv420p",
    ),
    "quality": VideoPreset(
        name="Quality",
        codec="libx264",
        preset="slow",
        crf=16,
        video_bitrate="8000k",
        audio_codec="aac",
        audio_bitrate="192k",
        fps=30,
        profile="high",
        level="4.2",
        pixel_format="yuv420p",
    ),
    # NEW: Ultra quality for viral production (requested by user)
    "ultra": VideoPreset(
        name="Ultra",
        codec="libx264",
        preset="slow",
        crf=12,  # Very high quality (lower = better)
        video_bitrate="18000k",  # 18 Mbps
        audio_codec="aac",
        audio_bitrate="320k",  # CD quality audio
        fps=60,
        profile="high",
        level="5.1",  # Higher level for better compatibility with 4K-ready players
        pixel_format="yuv420p",
    ),
    # v6.0: CINEMA PRESET - Maximum possible quality
    "cinema": VideoPreset(
        name="Cinema",
        codec="libx264",
        preset="veryslow",  # Maximum compression efficiency
        crf=10,  # Near-lossless quality
        video_bitrate="30000k",  # 30 Mbps
        audio_codec="aac",
        audio_bitrate="320k",
        fps=60,  # 60fps for smoothness
        profile="high",  # Better compatibility for social platforms
        level="5.2",  # 4K-ready
        pixel_format="yuv420p",
    ),
}


# Visual effects presets
EFFECTS_PRESETS: Dict[str, EffectsPreset] = {
    "subtle": EffectsPreset(
        name="Subtle",
        grain_intensity=6,
        vignette_strength=0.2,
        contrast_boost=1.03,
        color_grade_intensity=0.5,
        zoom_factor=0.002,
    ),
    "cinematic": EffectsPreset(
        name="Cinematic",
        grain_intensity=10,
        vignette_strength=0.3,
        contrast_boost=1.08,
        color_grade_intensity=1.0,
        zoom_factor=0.004,
    ),
    "intense": EffectsPreset(
        name="Intense",
        grain_intensity=15,
        vignette_strength=0.4,
        contrast_boost=1.12,
        color_grade_intensity=1.2,
        zoom_factor=0.006,
    ),
    # Balanced preset - optimized for viewer experience
    "balanced": EffectsPreset(
        name="Balanced",
        grain_intensity=5,           # Minimal grain for clean look
        vignette_strength=0.25,      # Gentle focus
        contrast_boost=1.06,         # Natural contrast
        color_grade_intensity=0.8,   # Subtle grading
        zoom_factor=0.003,           # Subtle motion
    ),
}


# Audio processing presets
AUDIO_PRESETS: Dict[str, AudioPreset] = {
    "broadcast": AudioPreset(
        name="Broadcast",
        target_loudness=-14.0,  # YouTube standard
        compression_threshold="-20dB",
        compression_ratio=3.0,
        highpass_freq=80,
    ),
    "dramatic": AudioPreset(
        name="Dramatic",
        # -14 LUFS is the platform target: YouTube normalises to it, and a
        # master delivered quieter than that is left alone rather than
        # lifted, so aiming lower just loses headroom.
        target_loudness=-14.0,
        compression_threshold="-18dB",
        compression_ratio=4.0,
        highpass_freq=60,
    ),
    "natural": AudioPreset(
        name="Natural",
        target_loudness=-14.0,
        compression_threshold="-24dB",
        compression_ratio=2.0,
        highpass_freq=100,
    ),
}


#: Narration pacing is calibrated per track because the two voices read at
#: different speeds against the same word budget maths. Both were measured on
#: real Fish narration, not guessed: PlotFlicks' denser hook-driven voice
#: produced 18.1 s from a 60-word script (3.3 words/s), while Sideplot's calm
#: documentary delivery measures 2.2 words/s. Keep every consumer importing
#: these instead of re-declaring a private copy.
PLOTFLICKS_WORDS_PER_SECOND = 3.3
SIDEPLOT_WORDS_PER_SECOND = 2.2


@dataclass(frozen=True)
class SideplotProfile:
    """Editorial, caption and audio defaults for the Sideplot brand.

    Values are the calm documentary defaults: restrained motion, hard cuts,
    one text overlay at a time, and a music bed that stays under narration.
    """

    name: str = "sideplot_default"
    series: str = "internet_sideplot"
    brand_name: str = "Sideplot"
    brand_handle: str = "@sideplot"

    # Format and delivery
    width: int = 1080
    height: int = 1920
    fps: int = 30
    min_duration_seconds: float = 15.0
    max_duration_seconds: float = 30.0
    video_crf: int = 21
    video_preset: str = "veryfast"
    audio_bitrate: str = "192k"
    # Single-pass loudnorm lands close to, but not exactly on, its true-peak
    # target, and AAC adds a little overshoot on top. A limiter after it is
    # what actually holds the delivered peak under the -1.5 dBTP gate.
    target_loudness: str = "loudnorm=I=-16:TP=-2.0:LRA=11,alimiter=limit=0.794:attack=5:release=50:level=disabled"

    # Script planning
    # Calibrated against measured Fish narration on documentary delivery, which
    # runs slower than conversational estimates. Overestimating here would let a
    # script through planning only to fail the 30s render gate.
    words_per_second: float = SIDEPLOT_WORDS_PER_SECOND
    max_shot_seconds: float = 3.5
    min_scene_seconds: float = 1.0
    # Enough shots for a full 30s video at roughly a 2.5s average cut, which is
    # the retention rhythm these shorts are built around. A script that needs
    # more is refused rather than truncated.
    max_scenes: int = 24
    min_scenes: int = 4
    caption_max_words: int = 5
    overlay_max_chars: int = 20
    max_overlays: int = 4
    overlay_scene_gap: int = 3

    # Caption and overlay typography (ASS colours are BGR with alpha prefix)
    caption_font: str = "Arial"
    caption_size: int = 48
    caption_primary: str = "&H00F4F1EA"
    caption_outline: str = "&H70000000"
    caption_margin_v: int = 270
    overlay_font: str = "Arial"
    overlay_size: int = 64
    overlay_primary: str = "&H00F4F1EA"
    overlay_outline: str = "&H70000000"
    overlay_margin_v: Dict[str, int] = None  # type: ignore[assignment]

    # Sound design
    music_gain_db: float = -26.0
    ambience_gain_db: float = -30.0
    sfx_gain_db: float = -16.0
    source_gain_db: float = -10.0
    duck_db: float = -12.0
    bed_gain_db: float = 0.0

    # Asset sourcing
    search_providers: tuple = ("wikimedia", "internet_archive", "pexels")
    video_min_height: int = 720
    video_preferred_height: int = 1920
    image_min_width: int = 900
    min_candidate_score: float = 1.0
    max_candidates_per_scene: int = 6
    max_asset_bytes: int = 120 * 1024 * 1024
    authentic_providers: tuple = ("internet_archive", "wikimedia")

    # What a finished run keeps in its review folder. Everything else is either
    # an intermediate or a byte copy of the same encode.
    keep_audio_stems: bool = bool(
        os.getenv("SIDEPLOT_AUDIO_STEMS", "").lower() in {"1", "true", "yes"}
    )
    keep_platform_copies: bool = bool(
        os.getenv("SIDEPLOT_PLATFORM_COPIES", "").lower() in {"1", "true", "yes"}
    )
    keep_preview: bool = os.getenv("SIDEPLOT_PREVIEW", "").lower() in {"1", "true", "yes"}

    def __post_init__(self) -> None:
        if self.overlay_margin_v is None:
            object.__setattr__(self, "overlay_margin_v", {"top": 170, "center": 90, "bottom": 430})

    @classmethod
    def from_env(cls) -> "SideplotProfile":
        """Apply the small set of operational overrides an operator may need."""
        overrides: Dict[str, object] = {}

        def _float(name: str, default: float) -> float:
            try:
                return float(os.getenv(name, default))
            except (TypeError, ValueError):
                return default

        def _int(name: str, default: int) -> int:
            try:
                return int(float(os.getenv(name, default)))
            except (TypeError, ValueError):
                return default

        if os.getenv("SIDEPLOT_WORDS_PER_SECOND"):
            overrides["words_per_second"] = _float("SIDEPLOT_WORDS_PER_SECOND", cls.words_per_second)
        if os.getenv("SIDEPLOT_MAX_SHOT_SECONDS"):
            overrides["max_shot_seconds"] = _float("SIDEPLOT_MAX_SHOT_SECONDS", cls.max_shot_seconds)
        if os.getenv("SIDEPLOT_MAX_SCENES"):
            overrides["max_scenes"] = _int("SIDEPLOT_MAX_SCENES", cls.max_scenes)
        if os.getenv("SIDEPLOT_CAPTION_MAX_WORDS"):
            overrides["caption_max_words"] = _int("SIDEPLOT_CAPTION_MAX_WORDS", cls.caption_max_words)
        if os.getenv("SIDEPLOT_VIDEO_CRF"):
            overrides["video_crf"] = _int("SIDEPLOT_VIDEO_CRF", cls.video_crf)
        providers = os.getenv("SIDEPLOT_SEARCH_PROVIDERS", "").strip()
        if providers:
            overrides["search_providers"] = tuple(
                part.strip().lower() for part in providers.split(",") if part.strip()
            )
        return cls(**overrides)  # type: ignore[arg-type]


# The active Sideplot profile, read once so every stage shares one calibration.
SIDEPLOT_PROFILE = SideplotProfile.from_env()
# Backwards-compatible misspelling retained for existing imports.
SIDELPLOT_PROFILE = SIDEPLOT_PROFILE

#: Narration provider for Sideplot and brief videos. Those routes default to
#: the paid ElevenLabs voice; the rest of the pipeline keeps its own default.
#: ``SIDEPLOT_TTS_PROVIDER=openrouter`` selects the Fish Audio route instead.
SIDEPLOT_DEFAULT_TTS_PROVIDER = "elevenlabs"
#: Providers the Sideplot/brief narration routes can dispatch to.
SIDEPLOT_TTS_PROVIDERS = ("elevenlabs", "openrouter")


def sideplot_tts_provider() -> str:
    """The explicitly requested Sideplot narration provider, if any.

    An empty result means "use the package's own choice, else the default".
    A misspelled value fails loudly instead of silently using another paid route.
    """
    requested = os.getenv("SIDEPLOT_TTS_PROVIDER", "").strip().lower()
    if requested and requested not in SIDEPLOT_TTS_PROVIDERS:
        raise ValueError(
            f"SIDEPLOT_TTS_PROVIDER={requested!r} is not supported; "
            f"use one of {', '.join(SIDEPLOT_TTS_PROVIDERS)}"
        )
    return requested


# Default pipeline configuration
class PipelineConfig:
    """Configuration for the entire pipeline."""

    # Video settings - high quality without paying the cinema preset cost by default
    video_preset: str = "quality"
    target_resolution: tuple = (1080, 1920)  # 9:16 portrait for Shorts
    target_fps: int = 30
    max_duration: int = 30  # seconds
    min_duration: int = 15  # seconds

    # Effects settings
    effects_preset: str = "cinematic"

    # Audio settings
    audio_preset: str = "dramatic"
    # Fish Audio via OpenRouter is the default narration provider. Chatterbox
    # remains available only when explicitly selected with tts_provider.
    use_chatterbox: bool = False
    chatterbox_fallback: bool = os.getenv(
        "PLOTFLICKS_CHATTERBOX_FALLBACK", "1"
    ).lower() in {"1", "true", "yes"}
    tts_provider: str = os.getenv("PLOTFLICKS_TTS_PROVIDER", "openrouter")
    openrouter_tts_model: str = os.getenv(
        "OPENROUTER_TTS_MODEL", "fish-audio/s2.1-pro-free:free"
    )
    openrouter_tts_response_format: str = os.getenv(
        "OPENROUTER_TTS_RESPONSE_FORMAT", "mp3"
    )
    tts_style_version: str = "natural-sync-v2"
    use_background_music: bool = True
    background_music_volume: float = 0.18
    music_fade_in: float = 0.5
    music_fade_out: float = 1.2

    # AI Generation settings
    ai_provider: str = "groq"  # "groq" (fast) or "gemini" (quality)
    use_ai_stories: bool = True  # Use AI for story generation
    ai_fallback_to_templates: bool = True  # Fall back to templates if AI fails
    story_candidate_count: int = 3  # Generate, score, and keep the strongest concept
    minimum_viral_score: float = 72.0
    save_viral_audit: bool = True

    # Advanced editing settings
    use_multi_asset_editing: bool = True  # Use multiple clips per video
    num_clip_segments: int = 8  # More frequent visual changes for Shorts feed retention
    transition_style: str = "mood_based"  # "mood_based", "crossfade", "dip_black", "glitch"
    subtitle_style: str = "kinetic_word_by_word"
    # Design-system theme used for measured captions and the burned-in hook.
    caption_theme: str = "default"
    # Production QA blocks the build on any error-severity gate. ``--qa-warn``
    # or qa_strict=False downgrades that to a recorded warning.
    qa_strict: bool = True
    render_workers: int = 1
    asset_download_workers: int = 4
    cache_enabled: bool = True
    # This workstation is CPU-only. Keep NVENC opt-in so FFmpeg cannot select
    # a compiled-but-unusable h264_nvenc encoder without an NVIDIA runtime.
    use_hardware_encoder: bool = False
    enable_stage_resume: bool = True
    strict_content_validation: bool = True
    retain_run_assets: bool = True
    enable_queue: bool = False

    # Output settings
    output_format: str = "mp4"
    extract_thumbnail: bool = True
    thumbnail_timestamp: float = 0.5  # 50% through video
    content_root: str = str(_CONTENT_ROOT)
    content_dir: str = str(_CONTENT_ROOT / "Final Videos")
    scripts_dir: str = str(_CONTENT_ROOT / "Scripts")
    final_videos_dir: str = str(_CONTENT_ROOT / "Final Videos")

    # Sideplot output: one folder per finished video, beside the work and the
    # shared caches so a re-render never re-downloads or re-speaks anything.
    sideplot_root: str = str(Path(os.getenv("SIDEPLOT_ROOT", str(_CONTENT_ROOT / "Sideplot"))).expanduser())
    sideplot_videos_dir: str = str(Path(sideplot_root) / "Videos")
    sideplot_work_dir: str = str(Path(sideplot_root) / "Work")
    sideplot_cache_dir: str = str(Path(sideplot_root) / "Cache")
    # A review folder holds the video, the cover and the records, nothing more.
    # The platform exports are byte copies of one encode, and the WAV stems are
    # intermediates, so neither is written unless it is asked for.
    sideplot_platform_copies: bool = SIDELPLOT_PROFILE.keep_platform_copies
    sideplot_audio_stems: bool = SIDELPLOT_PROFILE.keep_audio_stems
    sideplot_preview: bool = SIDELPLOT_PROFILE.keep_preview

    # Asset directories (relative to project root)
    assets_dir: str = str(_CONTENT_ROOT / "Assets")
    music_dir: str = str(_CONTENT_ROOT / "Assets" / "library" / "music")
    sfx_dir: str = str(_CONTENT_ROOT / "Assets" / "library" / "audio" / "sfx")
    visuals_dir: str = str(_CONTENT_ROOT / "Assets" / "library" / "visuals")
    cache_dir: str = str(_CONTENT_ROOT / "Assets" / "cache")

    # ClipNova keeps source ingestion isolated from the existing Shorts asset
    # library and final-video folders.
    clipnova_root: str = str(_CONTENT_ROOT / "ClipNova")
    clipnova_incoming_dir: str = str(_CONTENT_ROOT / "ClipNova" / "Incoming")
    clipnova_manifest_dir: str = str(_CONTENT_ROOT / "ClipNova" / "Manifest")
    clipnova_working_dir: str = str(_CONTENT_ROOT / "ClipNova" / "Working")
    clipnova_final_videos_dir: str = str(
        _CONTENT_ROOT / "ClipNova" / "Final Videos"
    )
    clipnova_rejected_dir: str = str(_CONTENT_ROOT / "ClipNova" / "Rejected")

    # ClipNova-specific configuration options
    clipnova_max_highlights: int = 1
    clipnova_min_highlight_duration: float = 15.0
    clipnova_max_highlight_duration: float = 30.0
    clipnova_max_clip_seconds: float = 30.0
    clipnova_enable_metadata: bool = True
    clipnova_music_volume: float = 0.1
    clipnova_highlight_energy_threshold: float = 1.5
    clipnova_metadata_provider: str = "groq"

    # ClipNova auto-fetch configuration (trending gaming clip discovery)
    clipnova_max_clips: int = 1
    clipnova_max_source_minutes: int = 30
    clipnova_region: str = "US"

    # ClipNova AI commentary voiceover
    clipnova_enable_commentary: bool = True
    clipnova_commentary_voice: str = "en-US-ChristopherNeural"
    clipnova_commentary_volume: float = 1.0
    clipnova_game_audio_volume: float = 0.25
    clipnova_commentary_provider: str = "openrouter"

    @classmethod
    def get_clipnova_dirs(cls, content_root: str | Path | None = None) -> Dict[str, Path]:
        """Return ClipNova directories, optionally rooted in a test workspace."""
        root = Path(content_root or cls.content_root).expanduser()
        clipnova = root / "ClipNova"
        return {
            "root": clipnova,
            "incoming": clipnova / "Incoming",
            "manifest": clipnova / "Manifest",
            "working": clipnova / "Working",
            "final_videos": clipnova / "Final Videos",
            "rejected": clipnova / "Rejected",
        }

    @classmethod
    def get_video_preset(cls) -> VideoPreset:
        return VIDEO_PRESETS[cls.video_preset]

    @classmethod
    def get_effects_preset(cls) -> EffectsPreset:
        return EFFECTS_PRESETS[cls.effects_preset]

    @classmethod
    def get_audio_preset(cls) -> AudioPreset:
        return AUDIO_PRESETS[cls.audio_preset]

    @classmethod
    def get_sideplot_profile(cls) -> SideplotProfile:
        return SIDELPLOT_PROFILE

    @classmethod
    def get_sideplot_dirs(cls, sideplot_root: str | Path | None = None) -> Dict[str, Path]:
        """Return the Sideplot folders, optionally rooted in a test workspace."""
        root = Path(sideplot_root or cls.sideplot_root).expanduser()
        return {
            "root": root,
            "videos": root / "Videos",
            "work": root / "Work",
            "cache": root / "Cache",
        }


# Convenience exports
DEFAULT_VIDEO_PRESET = VIDEO_PRESETS["balanced"]
DEFAULT_EFFECTS_PRESET = EFFECTS_PRESETS["cinematic"]
DEFAULT_AUDIO_PRESET = AUDIO_PRESETS["broadcast"]

