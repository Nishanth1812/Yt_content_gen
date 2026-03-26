"""
Quality Configuration and Presets for the PlotFlicks Pipeline.
Centralized settings for encoding, effects, and processing.
"""
from dataclasses import dataclass
from typing import Dict, List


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
    
    def get_ffmpeg_params(self) -> List[str]:
        """Get FFmpeg parameters for this preset."""
        return [
            '-profile:v', self.profile,
            '-level', self.level,
            '-pix_fmt', self.pixel_format,
            '-movflags', '+faststart',
            '-crf', str(self.crf),
        ]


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
        crf=15,
        video_bitrate="12000k",
        audio_codec="aac",
        audio_bitrate="256k",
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
    # Viral preset (legacy - use balanced instead)
    "viral": EffectsPreset(
        name="Viral",
        grain_intensity=8,
        vignette_strength=0.35,
        contrast_boost=1.10,
        color_grade_intensity=1.1,
        zoom_factor=0.005,
    ),
    # NEW v6.0: Balanced preset - optimized for viewer experience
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
        target_loudness=-16.0,  # Slightly quieter for impact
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


# Default pipeline configuration
class PipelineConfig:
    """Configuration for the entire pipeline."""
    
    # Video settings - ULTRA QUALITY for viral production
    video_preset: str = "cinema"
    target_resolution: tuple = (1080, 1920)  # 9:16 portrait for Shorts
    max_duration: int = 60  # seconds
    min_duration: int = 15  # seconds
    
    # Effects settings
    effects_preset: str = "cinematic"
    
    # Audio settings
    audio_preset: str = "dramatic"
    use_chatterbox: bool = True  # Use Chatterbox TTS (CPU mode)
    chatterbox_fallback: bool = True  # Fall back to edge-tts on failure
    use_background_music: bool = True
    background_music_volume: float = 0.18
    music_fade_in: float = 0.5
    music_fade_out: float = 1.2
    
    # AI Generation settings
    ai_provider: str = "groq"  # "groq" (fast) or "gemini" (quality)
    use_ai_stories: bool = True  # Use AI for story generation
    ai_fallback_to_templates: bool = True  # Fall back to templates if AI fails
    
    # Advanced editing settings
    use_multi_asset_editing: bool = True  # Use multiple clips per video
    num_clip_segments: int = 5  # Number of different clips to use
    transition_style: str = "mood_based"  # "mood_based", "crossfade", "dip_black", "glitch"
    subtitle_style: str = "kinetic_word_by_word"
    
    # Output settings
    output_format: str = "mp4"
    extract_thumbnail: bool = True
    thumbnail_timestamp: float = 0.5  # 50% through video
    
    @classmethod
    def get_video_preset(cls) -> VideoPreset:
        return VIDEO_PRESETS[cls.video_preset]
    
    @classmethod
    def get_effects_preset(cls) -> EffectsPreset:
        return EFFECTS_PRESETS[cls.effects_preset]
    
    @classmethod
    def get_audio_preset(cls) -> AudioPreset:
        return AUDIO_PRESETS[cls.audio_preset]


# ═══════════════════════════════════════════════════════════════════════════════
# RETENTION CONFIG v6.1 (OPTIMIZED - Scroll-stopping but professional)
# 
# Key insight: v6.0 was TOO PASSIVE. Viewers scroll if nothing grabs them.
# v6.1 restores effective hooks while keeping quality high.
# ═══════════════════════════════════════════════════════════════════════════════
class RetentionConfig:
    """Optimized settings for scroll-stopping viewer retention."""
    
    # OPTIMIZED HOOK v6.1 (Scroll-stopping but professional)
    aggressive_hook_enabled: bool = True    # Enabled - critical for retention
    hook_duration: float = 0.4              # 0.4s punchy hook
    hook_flash_enabled: bool = True         # 25% visible brightness
    hook_shake_enabled: bool = True         # Enabled - subtle but effective
    hook_rgb_glitch: bool = False           # Disabled - hurts quality
    hook_color_invert: bool = False         # Disabled
    hook_text_overlay: bool = True          # Keep for mystery engagement
    
    # AUDIO v6.0 - NATURAL
    start_impact_enabled: bool = True       # Keep for hook
    start_impact_volume: float = 1.0        # Normal volume
    tension_riser_enabled: bool = True      # Good for horror
    reveal_impact_enabled: bool = True      # Good for climax
    jump_scare_enabled: bool = False        # Disabled - cheap trick
    heartbeat_enabled: bool = True          # Subtle tension builder
    pre_reveal_duck_enabled: bool = True    # Good for impact
    
    # OPTIMIZED PACING v6.1 - fast enough to retain
    pattern_interrupts_enabled: bool = True
    interrupt_base_times: tuple = (2.5, 5.5, 9.0)  # More frequent
    interrupt_randomize: bool = True
    interrupt_type: str = "zoom_pulse"     # Visible effect
    
    # ACTIVE MOTION (keeps energy high)
    micro_zoom_enabled: bool = True
    micro_zoom_interval: float = 1.0        # Every 1s for energy
    
    # VISIBLE VISUAL CHANGE
    forced_visual_change_enabled: bool = True
    forced_visual_change_interval: float = 2.0  # Every 2s
    
    # SUBTLE REVEAL
    reveal_flash_enabled: bool = True
    reveal_flash_offset: float = 0.8        # 0.8s before end
    reveal_glitch_enabled: bool = False     # Disabled
    
    # OPTIMIZED PACING v6.1 (fast cuts that retain)
    aggressive_pacing: bool = True
    min_clip_duration: float = 0.6          # 0.6s - keeps energy high
    max_clip_duration: float = 1.5          # 1.5s - don't let clips drag
    escalation_enabled: bool = True         # Visible escalation
    
    # STORY-DRIVEN
    loop_enabled: bool = True
    second_person_ending: bool = True       # "It's behind you" - effective
    rewatch_easter_egg: bool = False        # Disabled - confusing

    # ═══════════════════════════════════════════════════════════════════════
    # OUTLIER EFFECTS - ALL DISABLED (hurt more than help)
    # ═══════════════════════════════════════════════════════════════════════
    hidden_shadow_enabled: bool = False
    hidden_shadow_probability: float = 0.0
    
    subliminal_flash_enabled: bool = False
    subliminal_flash_probability: float = 0.0
    subliminal_flash_duration: int = 0
    
    hidden_text_enabled: bool = False
    hidden_text_probability: float = 0.0
    hidden_text_opacity: int = 0


# Convenience exports
DEFAULT_VIDEO_PRESET = VIDEO_PRESETS["balanced"]
DEFAULT_EFFECTS_PRESET = EFFECTS_PRESETS["cinematic"]
DEFAULT_AUDIO_PRESET = AUDIO_PRESETS["broadcast"]

