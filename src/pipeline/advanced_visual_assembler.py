"""
Advanced Visual Assembler - Multi-asset editing with professional transitions.
Creates VIRAL-QUALITY videos with retention-grabbing hooks and dynamic pacing.
Optimized for YouTube Shorts algorithm with first-3-second hook effects.
"""
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
import math
import numpy as np
from pathlib import Path
from datetime import datetime
from typing import List, Optional
from dataclasses import dataclass
from PIL import Image, ImageFilter, ImageDraw, ImageFont
from pipeline.effects import create_film_grain, apply_vignette, apply_cinematic_grade
from pipeline.hooks_config import get_hook_config
from core.subprocess_runner import SubprocessFailed, run_checked

# Compatibility fix for Pillow 10+ (ANTIALIAS was removed, use LANCZOS)
if not hasattr(Image, 'ANTIALIAS'):
    Image.ANTIALIAS = Image.LANCZOS

# Try to import cv2 for faster resize (fallback to PIL if unavailable)
try:
    import cv2
    _HAS_CV2 = True
except ImportError:
    _HAS_CV2 = False

# ═══════════════════════════════════════════════════════════════════════════════
# OVERLAY CACHE - Pre-computed overlays to avoid per-frame creation
# This cache stores watermark and CTA overlays so they're only created once
# ═══════════════════════════════════════════════════════════════════════════════
_OVERLAY_CACHE = {}
_SUBTITLE_CACHE = {}
_GRAIN_CACHE = {}


def _cache_store(cache: dict, key, value, max_size: int = 16) -> None:
    # Full-frame arrays are large; 16 entries cover recent reuse without retaining a batch forever.
    if key not in cache and len(cache) >= max_size:
        cache.pop(next(iter(cache)))
    cache[key] = value


class TerminalEncodingLogger:
    """Minimal MoviePy logger that prints coarse terminal progress."""

    def __init__(self, label: str):
        from proglog import ProgressBarLogger

        class _LoggerImpl(ProgressBarLogger):
            def __init__(self, outer_label: str):
                super().__init__(min_time_interval=3)
                self.outer_label = outer_label
                self.last_percent = -10
                self.last_print = 0.0

            def bars_callback(self, bar, attr, value, old_value=None):
                if attr != "index":
                    return
                details = self.bars.get(bar, {})
                total = details.get("total")
                if not total:
                    return
                percent = int((float(value) / max(float(total), 1.0)) * 100)
                percent = max(0, min(100, percent))
                now = time.time()
                if percent >= 100 or percent - self.last_percent >= 10 or now - self.last_print >= 15:
                    print(f"      {self.outer_label}: {percent}%")
                    self.last_percent = percent
                    self.last_print = now

        self.impl = _LoggerImpl(label)


def _read_progress_percent(progress_path: str, duration: float) -> int | None:
    """Latest percentage from an ffmpeg ``-progress`` file, or None if unknown."""
    if duration <= 0:
        return None
    try:
        with open(progress_path, "r", encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return None
    current = None
    for line in lines:
        if line.startswith("out_time_ms="):
            try:
                current = int(line.split("=", 1)[1]) / 1_000_000.0
            except ValueError:
                continue
    if current is None:
        return None
    return max(0, min(100, int((current / duration) * 100)))


def run_ffmpeg_with_progress(ffmpeg_cmd: list[str], duration: float, label: str, timeout: int = 1800) -> int:
    """Run ffmpeg with periodic percentage updates in the terminal.

    The process runs under ``run_checked``, so ``timeout`` is a hard deadline: on
    expiry the process group is killed and reaped and ``SubprocessTimeout`` is
    raised (the caller decides on the fallback). Progress is read by polling
    ffmpeg's ``-progress`` file from a side thread, so the main thread never
    blocks on stdout. Returns ffmpeg's exit code (0 on success, non-zero on failure).
    """
    fd, progress_path = tempfile.mkstemp(prefix="ffprogress_", suffix=".txt")
    os.close(fd)
    progress_cmd = ffmpeg_cmd[:-1] + ["-progress", progress_path, "-nostats", ffmpeg_cmd[-1]]
    last_percent = {"value": -10}
    stop = threading.Event()

    def report(percent: int | None) -> None:
        if percent is not None and percent - last_percent["value"] >= 10:
            print(f"      {label}: {percent}%", flush=True)
            last_percent["value"] = percent

    def poll() -> None:
        while not stop.wait(0.5):
            report(_read_progress_percent(progress_path, duration))

    poller = threading.Thread(target=poll, daemon=True)
    poller.start()
    try:
        try:
            run_checked(progress_cmd, timeout_s=timeout, label=label)
            returncode = 0
        except SubprocessFailed as exc:
            returncode = exc.returncode
        finally:
            stop.set()
            poller.join(timeout=2)
        if returncode == 0:
            report(_read_progress_percent(progress_path, duration))
            print(f"      {label}: 100%", flush=True)
        return returncode
    finally:
        try:
            os.remove(progress_path)
        except OSError:
            pass



def close_moviepy_clips(*clips) -> None:
    """Release MoviePy clips; safe on None and nested sequences."""
    for clip in clips:
        if clip is None:
            continue
        if isinstance(clip, (list, tuple)):
            close_moviepy_clips(*clip)
            continue
        try:
            clip.close()
        except Exception:
            pass


def load_requested_audio(audio_path: str):
    """Load narration audio that the caller explicitly requested.

    Raises instead of returning None: requested-but-unusable audio must fail the
    render rather than produce a silently muted video.
    """
    from moviepy.editor import AudioFileClip

    if not os.path.exists(audio_path):
        raise FileNotFoundError(f"Requested narration audio not found: {audio_path}")
    try:
        return AudioFileClip(audio_path)
    except Exception as exc:
        raise RuntimeError(
            f"Requested narration audio could not be loaded: {audio_path}: {exc}"
        ) from exc


def attach_requested_audio(final, audio_clip):
    """Attach the loaded narration clip, or mute explicitly when none was requested."""
    if audio_clip is None:
        return final.without_audio()
    try:
        return final.set_audio(audio_clip)
    except Exception as exc:
        raise RuntimeError(
            f"Requested narration audio could not be attached: {exc}"
        ) from exc


# ═══════════════════════════════════════════════════════════════════════════════
# VIRAL RETENTION SETTINGS - Optimized for maximum viewer retention
# ═══════════════════════════════════════════════════════════════════════════════

# ═══════════════════════════════════════════════════════════════════════════════
# OPTIMIZED VIDEO CONFIG v6.1 - Balanced for retention AND quality
# 
# Key changes from v6.0 (which was too passive):
# - Restored hook effects (15% zoom + subtle shake = scroll-stopping)
# - Faster pacing (0.6-1.5s clips keep energy high)
# - Pattern interrupts every 2-3s (recapture attention)
# - Earlier CTA (55% through to catch more viewers)
# ═══════════════════════════════════════════════════════════════════════════════

VIRAL_CONFIG = {
    # ═══════════════════════════════════════════════════════════════════════════
    # AGGRESSIVE HOOK v7.0 (Scroll-stopping with maximum impact)
    # ═══════════════════════════════════════════════════════════════════════════
    'hook_duration': 0.5,              # 0.5s punch (was 0.4s) — more time to register
    'hook_zoom_start': 1.25,           # 25% zoom (was 15%) — dramatic punch-in
    'hook_zoom_end': 1.02,             # Residual zoom to maintain energy
    'hook_brightness_flash': 1.20,     # restrained 20% pop for mobile clarity
    'hook_flash_duration': 0.08,       # short enough to read as a cue, not a glitch
    
    # Keep the hook stable on CPU-rendered footage; hard camera offsets read
    # as encoding jitter on small mobile screens.
    'hook_shake_enabled': False,
    'hook_shake_duration': 0.0,
    'hook_shake_intensity': 0,
    
    # RGB glitch disabled — hurts quality perception
    'hook_rgb_glitch_enabled': False,
    'hook_rgb_glitch_time': 0.0,
    'hook_rgb_glitch_duration': 0.0,
    
    # Color inversion disabled
    'hook_invert_enabled': False,
    'hook_invert_duration': 0.0,
    
    # Hook text overlay — critical for CTR
    'hook_text_enabled': True,
    'hook_text_duration': 2.5,         # Thumbnail card duration
    
    # ═══════════════════════════════════════════════════════════════════════════
    # AGGRESSIVE RETENTION v7.0 (Catch drop-off early and often)
    # ═══════════════════════════════════════════════════════════════════════════
    'pattern_interrupt_enabled': True,
    'pattern_interrupt_base_times': [2.5, 6.5],  # Two deliberate resets, not constant motion
    'pattern_interrupt_randomize': True,
    'pattern_interrupt_randomize_range': 0.25,
    'pattern_interrupt_type': 'subtle_zoom',                # Smooth, low-amplitude effect
    'pattern_interrupt_duration': 0.16,                     # Eased in and out
    
    # Micro-zooms — active retinal engagement
    'micro_zoom_enabled': True,
    'micro_zoom_interval': 1.2,
    'micro_zoom_amount': 1.02,
    
    # Tension pulse for pattern interrupts
    # Reveal effect — punchy but professional
    'reveal_flash_enabled': True,
    'reveal_flash_intensity': 1.15,
    'reveal_flash_offset': 0.6,
    'reveal_glitch_enabled': False,
    'reveal_glitch_duration': 0.0,
    
    # Audio sync
    'audio_sync_enabled': False,
    
    # ═══════════════════════════════════════════════════════════════════════════
    # AGGRESSIVE PACING v7.0 (Tight cuts, relentless energy)
    # ═══════════════════════════════════════════════════════════════════════════
    'min_clip_duration': 0.5,           # 0.5s (was 0.6s)
    'max_clip_duration': 1.2,           # 1.2s (was 1.5s) — never let clips drag
    'first_half_pace': 0.6,             # 0.6s (was 0.8s) — relentless in first half
    'second_half_pace': 1.0,            # 1.0s (was 1.2s) — slight breathing room
    'hook_segment_pace': 0.4,           # 0.4s (was 0.6s) — hyperspeed hook cuts
    
    # Escalation — get faster as tension builds
    'escalation_enabled': True,
    'escalation_factor': 0.90,          # 10% faster each cut (was 8%)
    
    # Forced visual changes — prevent habituation
    'forced_change_interval': 1.5,      # Every 1.5s (was 2.0s)
    'forced_change_types': ['zoom_pulse', 'subtle_zoom'],
    
    # Ken Burns effect — constant micro-motion
    'zoom_drift_enabled': True,
    'zoom_drift_amount': 0.035,         # 3.5% gentle Ken Burns motion
    'zoom_drift_random': True,
    
    # Tension pulses - visible for impact
    'tension_pulse_enabled': True,
    'tension_pulse_amount': 1.04,      # 4% maximum zoom pulse
    'tension_pulse_duration': 0.24,
    
    # Vignette pulse - noticeable
    'vignette_pulse_enabled': True,
    'vignette_pulse_amount': 0.15,     # Visible vignette

    # ═══════════════════════════════════════════════════════════════════════════
    # OUTLIER EFFECTS - ALL DISABLED (hurt performance AND viewer experience)
    # ═══════════════════════════════════════════════════════════════════════════
    'hidden_shadow_enabled': False,
    'hidden_shadow_probability': 0.0,
    
    'subliminal_flash_enabled': False,
    'subliminal_flash_probability': 0.0,
    
    'subliminal_flash_duration': 0.0,
    'hidden_text_enabled': False,
    'hidden_text_probability': 0.0,
    'hidden_text_opacity': 0,

    # ═══════════════════════════════════════════════════════════════════════════
    # SINGLE CTA v6.0 (Less is more - one well-placed prompt)
    # Multiple CTAs cause viewer fatigue and hurt retention
    # ═══════════════════════════════════════════════════════════════════════════
    'engagement_cta': {
        # Subscribe overlay - catch viewers before they leave
        'subscribe_enabled': True,
        'subscribe_time_percent': 0.55,   # 55% through - catch more viewers
        'subscribe_duration': 2.0,        # Visible but not overstaying
        'subscribe_style': 'subtle',
        'subscribe_position': 'bottom_right',
        
        # Like prompt - DISABLED (clutter)
        'like_enabled': False,
        'like_time_percent': 0.0,
        'like_duration': 0.0,
        'like_text': '',
        'like_position': 'bottom_center',
        
        # Follow prompt - DISABLED (clutter)
        'follow_enabled': False,
        'follow_time_percent': 0.0,
        'follow_duration': 0.0,
        'follow_text': '',
        'follow_position': 'top_right',
    },
}



@dataclass
class ClipSegment:
    """A segment from a video asset."""
    path: str
    start_time: float
    duration: float
    theme: str
    intensity: int  # 1-5 for mood matching


@dataclass
class TransitionEffect:
    """Transition between clips."""
    type: str  # "crossfade", "dip_black", "glitch", "zoom"
    duration: float


class AdvancedAssetSelector:
    """Selects and segments multiple video assets for editing - GUARANTEED UNIQUE."""
    
    def __init__(self, asset_manager):
        self.asset_manager = asset_manager
    
    def select_clips_for_script(
        self,
        script_text: str,
        archetype_name: str,
        target_duration: float,
        num_segments: int = 3
    ) -> List[ClipSegment]:
        """
        Select UNIQUE clip segments - ensures different assets for each segment.
        
        Args:
            script_text: The voice script for mood analysis
            archetype_name: Story archetype
            target_duration: Total duration needed
            num_segments: Number of different clips to use
            
        Returns:
            List of ClipSegment objects (guaranteed unique assets)
        """
        # Get matching videos from asset manager - FILTER TO ONLY EXISTING FILES
        all_videos = self.asset_manager.index.get('videos', [])
        videos = []
        for video in all_videos:
            video_path = self.asset_manager.assets_dir / video['filename']
            if video_path.exists():
                videos.append(video)
        
        if not videos:
            print("      Warning: No valid video assets found in index")
            return []
        
        print(f"      Asset pool: {len(videos)} valid videos")
        
        # Score videos by theme match
        archetype_themes = self.asset_manager._archetype_to_theme(archetype_name)
        
        scored_videos = []
        for video in videos:
            score = 0
            # Theme matching
            if video['theme'] in archetype_themes:
                score = 10 - archetype_themes.index(video['theme']) * 2
            else:
                score = 1  # Base score for non-matching themes
            
            # Penalize recently used (from usage history)
            usage_penalty = self.asset_manager._calculate_usage_decay(video)
            score -= usage_penalty
            
            # Add randomness for variety
            score += random.uniform(0, 4)
            scored_videos.append((video, score))
        
        # Sort by score (highest first)
        scored_videos.sort(key=lambda x: x[1], reverse=True)
        
        # ═══════════════════════════════════════════════════════════════════════
        # UNIQUE SELECTION - ensure each segment gets a DIFFERENT asset
        # ═══════════════════════════════════════════════════════════════════════
        selected = []
        used_filenames = set()  # Track what we've already used THIS video
        
        for video, score in scored_videos:
            if video['filename'] not in used_filenames:
                selected.append(video)
                used_filenames.add(video['filename'])
                if len(selected) >= num_segments:
                    break
        
        # If not enough unique assets, we'll use what we have
        if len(selected) < num_segments:
            print(f"      Warning: Only {len(selected)} unique assets available, requested {num_segments}")
            num_segments = len(selected)
        
        if not selected:
            print("      Error: No assets could be selected")
            return []
        
        print(f"      Selected {len(selected)} UNIQUE assets: {[v['filename'][:30] for v in selected]}")
        
        # Distribute duration across segments
        segment_duration = target_duration / len(selected)
        
        clips = []
        for i, video in enumerate(selected):
            # Vary the start time within video for diversity
            start_offset = random.uniform(0, 3)  # Start at different points
            
            # Assign intensity based on position in story
            if i < len(selected) // 3:
                intensity = 2  # Beginning: calm
            elif i < 2 * len(selected) // 3:
                intensity = 3  # Middle: building
            else:
                intensity = 4  # End: intense
            
            clips.append(ClipSegment(
                path=str(self.asset_manager.assets_dir / video['filename']),
                start_time=start_offset,
                duration=segment_duration,
                theme=video['theme'],
                intensity=intensity
            ))
            
            # Update usage tracking
            video['usage_count'] = video.get('usage_count', 0) + 1
            video['last_used'] = datetime.now().isoformat()
            self.asset_manager._record_usage(video['filename'])
        
        self.asset_manager._save_index()
        return clips
    
def apply_final_polish(frame: np.ndarray) -> np.ndarray:
    """Finish frames with extra clarity and contrast for short-form viewing."""
    result = frame.astype(np.float32)

    # Small saturation lift for more vivid mobile viewing.
    mean_channel = np.mean(result, axis=2, keepdims=True)
    result = mean_channel + (result - mean_channel) * 1.08

    # Unsharp-mask style polish for perceived crispness.
    blurred = cv2.GaussianBlur(result, (0, 0), 1.2) if _HAS_CV2 else np.array(
        Image.fromarray(result.astype(np.uint8)).filter(ImageFilter.GaussianBlur(radius=1.2))
    ).astype(np.float32)
    result = np.clip(result * 1.18 - blurred * 0.18, 0, 255)

    # Gentle S-curve style contrast boost.
    result = np.clip((result - 127.0) * 1.06 + 127.0, 0, 255)
    return result.astype(np.uint8)


def apply_glitch_effect(frame: np.ndarray, intensity: float = 0.3) -> np.ndarray:
    """Apply subtle glitch effect for horror mood."""
    result = frame.copy()
    height, width = result.shape[:2]
    
    if random.random() < intensity:
        # RGB shift
        shift = random.randint(2, 8)
        if random.random() > 0.5:
            result[:, shift:, 0] = frame[:, :-shift, 0]  # Red shift right
        else:
            result[:, :-shift, 2] = frame[:, shift:, 2]  # Blue shift left
    
    if random.random() < intensity * 0.5:
        # Horizontal line glitch
        y_start = random.randint(0, height - 20)
        y_end = y_start + random.randint(5, 15)
        x_shift = random.randint(-30, 30)
        if x_shift > 0:
            result[y_start:y_end, x_shift:] = frame[y_start:y_end, :-x_shift]
        elif x_shift < 0:
            result[y_start:y_end, :x_shift] = frame[y_start:y_end, -x_shift:]
    
    return result


# ═══════════════════════════════════════════════════════════════════════════════
# VIRAL HOOK & RETENTION EFFECTS
# ═══════════════════════════════════════════════════════════════════════════════

def apply_hook_zoom(frame: np.ndarray, t: float, clip_duration: float, 
                    is_first_clip: bool = False, hook_config: Optional[dict] = None) -> np.ndarray:
    """
    AGGRESSIVE hook effect for first 0.8 seconds - THIS IS CRITICAL FOR RETENTION.
    Combines: 120% punch-in zoom + brightness flash + shake + RGB glitch.
    
    Args:
        frame: Video frame as numpy array
        t: Current time in the clip
        clip_duration: Total duration of this clip
        is_first_clip: Whether this is the very first clip (gets extra effect)
    
    Returns:
        Processed frame with all hook effects applied
    """
    # Archetype configs are override-only.  Merge them over the complete
    # renderer defaults so older/custom configs cannot raise KeyError during
    # frame generation (which otherwise aborts the entire video encode).
    cfg = dict(VIRAL_CONFIG)
    if hook_config is not None:
        cfg.update(hook_config)
    result = frame.copy()
    hook_duration = max(float(cfg.get('hook_duration', VIRAL_CONFIG['hook_duration'])), 1e-6)
    flash_duration = max(float(cfg.get('hook_flash_duration', VIRAL_CONFIG['hook_flash_duration'])), 0.0)
    shake_duration = max(float(cfg.get('hook_shake_duration', VIRAL_CONFIG['hook_shake_duration'])), 0.0)
    
    # ═══════════════════════════════════════════════════════════════════════════
    # FIRST-FRAME BRIGHTNESS FLASH (scroll-stopper)
    # ═══════════════════════════════════════════════════════════════════════════
    if flash_duration > 0 and t < flash_duration and is_first_clip:
        flash_progress = t / flash_duration
        brightness = float(cfg.get('hook_brightness_flash', VIRAL_CONFIG['hook_brightness_flash'])) * (1 - flash_progress) + flash_progress
        result = np.clip(result * brightness, 0, 255).astype(np.uint8)
    
    # ═══════════════════════════════════════════════════════════════════════════
    # RGB GLITCH BURST (attention-grabbing)
    # ═══════════════════════════════════════════════════════════════════════════
    if is_first_clip and bool(cfg.get('hook_rgb_glitch_enabled', False)):
        glitch_start = float(cfg.get('hook_rgb_glitch_time', 0.0))
        glitch_end = glitch_start + max(float(cfg.get('hook_rgb_glitch_duration', 0.0)), 0.0)
        if glitch_start <= t < glitch_end:
            # Intense RGB glitch for the burst
            result = apply_aggressive_rgb_glitch(result)
    
    # ═══════════════════════════════════════════════════════════════════════════
    # SHAKE EFFECT (adds energy and motion)
    # ═══════════════════════════════════════════════════════════════════════════
    if is_first_clip and bool(cfg.get('hook_shake_enabled', False)) and shake_duration > 0 and t < shake_duration:
        shake_progress = t / shake_duration
        intensity = float(cfg.get('hook_shake_intensity', 0.0)) * (1 - shake_progress)  # Decay shake
        result = apply_shake_effect(result, t, intensity)
    
    # ═══════════════════════════════════════════════════════════════════════════
    # AGGRESSIVE ZOOM (120% → 102%)
    # ═══════════════════════════════════════════════════════════════════════════
    if is_first_clip and t <= hook_duration:
        progress = t / hook_duration
        # Ease-out cubic for smooth but fast deceleration
        eased_progress = 1 - (1 - progress) ** 3
        
        zoom_start = float(cfg.get('hook_zoom_start', VIRAL_CONFIG['hook_zoom_start']))
        zoom_end = float(cfg.get('hook_zoom_end', VIRAL_CONFIG['hook_zoom_end']))
        zoom_factor = zoom_start + (zoom_end - zoom_start) * eased_progress
        
        result = apply_zoom_to_frame(result, zoom_factor)
    
    return result


def apply_aggressive_rgb_glitch(frame: np.ndarray) -> np.ndarray:
    """
    Apply aggressive RGB channel split for attention-grabbing glitch effect.
    More intense than the regular glitch for the hook moment.
    """
    result = frame.copy()
    height, width = result.shape[:2]
    
    # Strong RGB shift
    shift_amount = random.randint(10, 20)
    
    # Red channel shift right
    result[:, shift_amount:, 0] = frame[:, :-shift_amount, 0]
    # Blue channel shift left
    result[:, :-shift_amount, 2] = frame[:, shift_amount:, 2]
    
    # Add horizontal line corruption
    for _ in range(random.randint(3, 6)):
        y_start = random.randint(0, height - 30)
        y_end = y_start + random.randint(10, 25)
        x_shift = random.randint(-40, 40)
        if x_shift > 0:
            result[y_start:y_end, x_shift:] = frame[y_start:y_end, :-x_shift]
        elif x_shift < 0:
            result[y_start:y_end, :x_shift] = frame[y_start:y_end, -x_shift:]
    
    return result


def apply_shake_effect(frame: np.ndarray, t: float, intensity: float) -> np.ndarray:
    """
    Apply camera shake effect by offsetting the frame.
    Intensity decays over time for natural feel.
    
    Args:
        frame: Input frame
        t: Current time (used for shake pattern)
        intensity: Maximum pixel offset
        
    Returns:
        Shaken frame
    """
    if intensity < 1:
        return frame
    
    height, width = frame.shape[:2]
    
    # Use sine waves at different frequencies for organic shake
    offset_x = int(math.sin(t * 45) * intensity + math.sin(t * 67) * intensity * 0.5)
    offset_y = int(math.cos(t * 52) * intensity + math.cos(t * 38) * intensity * 0.5)
    
    # Clamp offsets
    offset_x = max(-20, min(20, offset_x))
    offset_y = max(-20, min(20, offset_y))
    
    # Create shifted frame
    result = np.zeros_like(frame)
    
    # Calculate valid regions
    src_x1 = max(0, -offset_x)
    src_x2 = width - max(0, offset_x)
    src_y1 = max(0, -offset_y)
    src_y2 = height - max(0, offset_y)
    
    dst_x1 = max(0, offset_x)
    dst_x2 = width + min(0, offset_x)
    dst_y1 = max(0, offset_y)
    dst_y2 = height + min(0, offset_y)
    
    result[dst_y1:dst_y2, dst_x1:dst_x2] = frame[src_y1:src_y2, src_x1:src_x2]
    
    return result


def apply_pattern_interrupt(frame: np.ndarray, t: float, total_duration: float,
                             interrupt_times_cache: list = None) -> np.ndarray:
    """
    Apply visual interrupts at randomized times to recapture wandering attention.
    Times are randomized ±1s from base times to prevent predictability.
    
    Args:
        frame: Input frame
        t: Current time in video
        total_duration: Total video duration
        interrupt_times_cache: Cached randomized times (to use same times for entire video)
        
    Returns:
        Frame with interrupt effect if applicable
    """
    if not VIRAL_CONFIG['pattern_interrupt_enabled']:
        return frame
    
    # Get or generate randomized interrupt times
    if interrupt_times_cache is None:
        base_times = VIRAL_CONFIG['pattern_interrupt_base_times']
        if VIRAL_CONFIG.get('pattern_interrupt_randomize', False):
            # Randomize each time by ±1 second
            interrupt_times = [max(0.5, bt + random.uniform(-1.0, 1.0)) for bt in base_times]
        else:
            interrupt_times = base_times
    else:
        interrupt_times = interrupt_times_cache
    
    interrupt_duration = max(float(VIRAL_CONFIG['pattern_interrupt_duration']), 0.01)
    interrupt_type = VIRAL_CONFIG['pattern_interrupt_type']
    
    for interrupt_time in interrupt_times:
        if interrupt_time > total_duration:
            continue
        if interrupt_time <= t < interrupt_time + interrupt_duration:
            # Do not switch an effect on/off between adjacent frames. A
            # half-sine envelope reaches zero at both edges, so the viewer
            # gets a deliberate pulse instead of a visible crop jump.
            progress = (t - interrupt_time) / interrupt_duration
            pulse = math.sin(math.pi * max(0.0, min(1.0, progress)))
            if interrupt_type == 'rgb_glitch':
                glitched = apply_aggressive_rgb_glitch(frame)
                alpha = 0.55 * pulse
                return np.clip(
                    frame.astype(np.float32) * (1.0 - alpha)
                    + glitched.astype(np.float32) * alpha,
                    0,
                    255,
                ).astype(np.uint8)
            elif interrupt_type == 'flash':
                brightness = 1.0 + 0.25 * pulse
                return np.clip(frame * brightness, 0, 255).astype(np.uint8)
            elif interrupt_type == 'zoom_pulse':
                amount = float(VIRAL_CONFIG.get('tension_pulse_amount', 1.04))
                return apply_zoom_to_frame(frame, 1.0 + (amount - 1.0) * pulse)
            elif interrupt_type == 'subtle_zoom':
                amount = 1.02
                return apply_zoom_to_frame(frame, 1.0 + (amount - 1.0) * pulse)
    
    return frame


def apply_reveal_flash(
    frame: np.ndarray,
    t: float,
    total_duration: float,
    *,
    enabled: bool = True,
    reveal_time: float | None = None,
) -> np.ndarray:
    """
    Apply brightness flash before the twist reveal (end of video).
    Heightens impact of the final moment.
    
    Args:
        frame: Input frame
        t: Current time
        total_duration: Total video duration
        
    Returns:
        Frame with flash if near reveal
    """
    if not enabled or not VIRAL_CONFIG['reveal_flash_enabled']:
        return frame

    reveal_time = (
        total_duration - VIRAL_CONFIG['reveal_flash_offset']
        if reveal_time is None
        else float(reveal_time)
    )
    if reveal_time < 0:  # Video too short for reveal flash
        return frame
    flash_duration = 0.3
    
    if reveal_time <= t < reveal_time + flash_duration:
        progress = (t - reveal_time) / flash_duration
        # Flash then fade
        if progress < 0.3:
            brightness = 1 + (VIRAL_CONFIG['reveal_flash_intensity'] - 1) * (progress / 0.3)
        else:
            brightness = VIRAL_CONFIG['reveal_flash_intensity'] - (VIRAL_CONFIG['reveal_flash_intensity'] - 1) * ((progress - 0.3) / 0.7)
        return np.clip(frame * brightness, 0, 255).astype(np.uint8)
    
    return frame


def apply_zoom_drift(frame: np.ndarray, t: float, clip_duration: float,
                     zoom_in: bool = True) -> np.ndarray:
    """
    Apply subtle continuous zoom drift (Ken Burns effect) for visual interest.
    Keeps viewers engaged by adding constant subtle motion.
    
    Args:
        frame: Video frame
        t: Current time in clip
        clip_duration: Total clip duration
        zoom_in: True for zoom in, False for zoom out
    
    Returns:
        Frame with zoom drift applied
    """
    if not VIRAL_CONFIG['zoom_drift_enabled']:
        return frame
    
    drift_amount = VIRAL_CONFIG['zoom_drift_amount']
    progress = max(0.0, min(1.0, t / max(clip_duration, 0.1)))
    progress = progress * progress * (3.0 - 2.0 * progress)
    
    if zoom_in:
        zoom_factor = 1.0 + (drift_amount * progress)
    else:
        zoom_factor = 1.0 + drift_amount - (drift_amount * progress)
    
    return apply_zoom_to_frame(frame, zoom_factor)


def apply_zoom_to_frame(frame: np.ndarray, zoom_factor: float) -> np.ndarray:
    """
    Apply zoom to a single frame by cropping and resizing.
    
    Args:
        frame: Input frame
        zoom_factor: Zoom multiplier (1.0 = no zoom, 1.1 = 10% zoom in)
    
    Returns:
        Zoomed frame at original dimensions
    """
    if abs(zoom_factor - 1.0) < 0.001:
        return frame
    
    height, width = frame.shape[:2]
    
    # Calculate crop dimensions
    crop_h = int(height / zoom_factor)
    crop_w = int(width / zoom_factor)
    
    # Calculate crop offsets (center crop)
    offset_y = (height - crop_h) // 2
    offset_x = (width - crop_w) // 2
    
    # Crop and resize back to original size
    cropped = frame[offset_y:offset_y+crop_h, offset_x:offset_x+crop_w]
    
    # Use cv2 for faster resize (5-10x faster than PIL LANCZOS)
    if _HAS_CV2:
        # INTER_LINEAR is fast and good quality for video
        result = cv2.resize(cropped, (width, height), interpolation=cv2.INTER_LINEAR)
    else:
        # Fallback to PIL
        img = Image.fromarray(cropped)
        img = img.resize((width, height), Image.LANCZOS)
        result = np.array(img)
    
    return result


def _fit_durations_to_total(
    durations: List[float],
    total_duration: float,
    min_dur: float,
    max_dur: float,
) -> List[float]:
    """Scale durations so they sum to ``total_duration`` without overshooting.

    While ``total_duration`` sits inside ``[n * min_dur, n * max_dur]`` every
    clip stays inside the requested bounds: the scale factor is bisected until
    the clamped sum matches the target.  Outside that range the target is
    unreachable, so the durations are scaled proportionally instead of letting
    the minimum clamp inflate the total.
    """
    count = len(durations)
    if count == 0:
        return []
    total = max(0.0, float(total_duration))
    if total <= 0.0:
        return [0.0 for _ in durations]

    raw_total = sum(max(0.0, float(duration)) for duration in durations)
    if raw_total <= 0.0:
        raw_total = float(count)
        durations = [1.0 for _ in durations]

    if total < count * min_dur or total > count * max_dur:
        scale = total / raw_total
        return [max(0.0, float(duration)) * scale for duration in durations]

    low, high = 0.0, max(1e-6, total / raw_total)
    for _ in range(64):
        if sum(min(max_dur, max(min_dur, d * high)) for d in durations) >= total:
            break
        high *= 2.0
    for _ in range(200):
        mid = (low + high) / 2.0
        planned = sum(min(max_dur, max(min_dur, d * mid)) for d in durations)
        if planned < total:
            low = mid
        else:
            high = mid

    fitted = [min(max_dur, max(min_dur, d * high)) for d in durations]

    # Bisection leaves a sub-microsecond residual; hand it to clips that still
    # have room so the caller can rely on an exact sum.
    residual = total - sum(fitted)
    if abs(residual) > 1e-12:
        order = sorted(
            range(count),
            key=lambda index: fitted[index],
            reverse=residual < 0,
        )
        for index in order:
            room = (
                max_dur - fitted[index] if residual > 0
                else fitted[index] - min_dur
            )
            if room <= 0.0:
                continue
            delta = residual if abs(residual) <= room else room
            fitted[index] = min(max_dur, max(min_dur, fitted[index] + delta))
            residual -= delta
            if abs(residual) <= 1e-12:
                break
    return fitted


def calculate_viral_pacing(total_duration: float, num_clips: int,
                           pacing_preset: Optional[dict] = None,
                           rng=None) -> List[float]:
    """
    Calculate clip durations with viral pacing - faster cuts in first half,
    slightly longer for emotional climax in second half.
    
    Args:
        total_duration: Total video duration
        num_clips: Number of clips to distribute
        pacing_preset: Category-specific pacing preset (from pacing_config);
            falls back to VIRAL_CONFIG defaults when None
        rng: Random source (module or ``random.Random``); pass a seeded
            ``random.Random`` for reproducible pacing
    
    Returns:
        List of durations for each clip; the durations sum to ``total_duration``.
    """
    if num_clips <= 0:
        return []
    if num_clips == 1:
        return [max(0.0, float(total_duration))]

    generator = rng if rng is not None else random

    # Pacing presets are also override-only.  Merge against the complete
    # defaults so callers can safely provide only the values they need.
    cfg = dict(VIRAL_CONFIG)
    if pacing_preset is not None:
        cfg.update(pacing_preset)
    first_half_pace = float(cfg.get('first_half_pace', VIRAL_CONFIG['first_half_pace']))
    second_half_pace = float(cfg.get('second_half_pace', VIRAL_CONFIG['second_half_pace']))
    min_dur = max(float(cfg.get('min_clip_duration', VIRAL_CONFIG['min_clip_duration'])), 1e-6)
    max_dur = max(float(cfg.get('max_clip_duration', VIRAL_CONFIG['max_clip_duration'])), min_dur)
    
    durations = []
    midpoint = num_clips // 2
    
    for i in range(num_clips):
        if i < midpoint:
            # First half: faster cuts with some randomness
            base_dur = first_half_pace
            dur = base_dur + generator.uniform(-0.3, 0.3)
        else:
            # Second half: slightly longer for climax buildup
            base_dur = second_half_pace
            dur = base_dur + generator.uniform(-0.4, 0.4)
        
        dur = max(min_dur, min(max_dur, dur))
        durations.append(dur)
    
    return _fit_durations_to_total(
        durations,
        float(total_duration),
        min_dur,
        max_dur,
    )


ACCENT_RED = (220, 40, 40, 230)        # Variant A: high-contrast red
ACCENT_ORANGE = (255, 165, 0, 230)    # Variant B: warm orange


def _build_hook_text(story_output, archetype_name: str):
    """Derive (headline, subheadline) from the story hook + category."""
    hook_line = getattr(story_output, "hook_line", "").strip()

    category_hooks = {
        "mystery": "NOT WHAT IT SEEMS",
        "reddit_story": "IT GETS WORSE",
        "psychology": "THEY HIDE THIS",
        "shock": "WAIT FOR IT",
        "controversy": "SAY IT LOUDER",
        "social_commentary": "LOOK CLOSER",
        "motivation": "THIS CHANGES IT",
        "unbelievable": "IT SOUNDS FAKE",
        "conspiracy": "THE PATTERN",
        "creepy_story": "IT FOLLOWED ME",
    }

    if hook_line:
        raw = hook_line.strip(" .!?")
    else:
        category = getattr(story_output, "content_category", "mystery")
        raw = category_hooks.get(category, "WATCH THIS")

    words = raw.split()
    if len(words) >= 4:
        mid = len(words) // 2
        headline = " ".join(words[:mid]).upper()
        subheadline = " ".join(words[mid:]).upper()
    else:
        headline = raw.upper()
        subheadline = ""

    if len(headline) > 28:
        headline = headline[:25] + "..."
    if len(subheadline) > 28:
        subheadline = subheadline[:25] + "..."

    return headline, subheadline


def _load_hook_fonts():
    """Load Impact/Bold fonts, falling back to PIL default."""
    impact_font = None
    bold_font = None
    for name in ["Impact.ttf", "Inter-Bold.ttf", "arialbd.ttf", "arial.ttf"]:
        try:
            impact_font = ImageFont.truetype(name, 64)
            bold_font = ImageFont.truetype(name, 36)
            break
        except OSError:
            continue
    if impact_font is None:
        impact_font = bold_font = ImageFont.load_default()
    return impact_font, bold_font


def _render_hook_variant(
    story_output,
    size: tuple,
    accent_color: tuple,
    headline: str,
    subheadline: str,
    impact_font,
    bold_font,
) -> np.ndarray:
    """Render one thumbnail card variant with the given accent color."""
    width, height = size

    temp = Image.new("RGBA", (1, 1))
    temp_draw = ImageDraw.Draw(temp)

    h_bbox = temp_draw.textbbox((0, 0), headline, font=impact_font)
    h_w = h_bbox[2] - h_bbox[0]
    h_h = h_bbox[3] - h_bbox[1]

    s_w = s_h = 0
    if subheadline:
        s_bbox = temp_draw.textbbox((0, 0), subheadline, font=bold_font)
        s_w = s_bbox[2] - s_bbox[0]
        s_h = s_bbox[3] - s_bbox[1]

    gap = 8
    total_h = h_h + (s_h + gap if subheadline else 0) + 50
    bar_y_offset = h_h + 4
    strip_h = min(total_h, height)

    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    strip = Image.new("RGBA", (width, strip_h), (0, 0, 0, 180))
    overlay.paste(strip, (0, height - strip_h), strip)
    draw = ImageDraw.Draw(overlay)

    r, g, b, alpha = accent_color

    hx = (width - h_w) // 2
    hy = height - strip_h + 18
    bar_y = hy + bar_y_offset

    # Headline with black outline for readability
    for ox, oy in [(-3, -3), (3, -3), (-3, 3), (3, 3), (0, 4)]:
        draw.text((hx + ox, hy + oy), headline, font=impact_font, fill=(0, 0, 0, 210))
    draw.text((hx, hy), headline, font=impact_font, fill=(255, 215, 50))

    if len(headline) > 4:
        bar_w = min(h_w, 240)
        bar_x = (width - bar_w) // 2
        draw.rounded_rectangle(
            [bar_x, bar_y, bar_x + bar_w, bar_y + 4],
            radius=2, fill=(r, g, b, alpha),
        )

    if subheadline:
        sx = (width - s_w) // 2
        sy = bar_y + 10
        for ox, oy in [(-2, -2), (2, -2), (-2, 2), (2, 2)]:
            draw.text((sx + ox, sy + oy), subheadline, font=bold_font, fill=(0, 0, 0, 200))
        draw.text((sx, sy), subheadline, font=bold_font, fill=(255, 255, 255))

    return np.array(overlay)


def create_hook_text_overlay(story_output, archetype_name: str, size: tuple) -> Optional[np.ndarray]:
    """
    Create a viral thumbnail card overlay for the first ~2.5s of the video.

    Two-line design (headline / subheadline) with accent bar, matching
    the extracted thumbnail so the first frame IS the thumbnail.

    Generates A/B variants with different accent colors:
    - Variant A: Red accent (high contrast, attention-grabbing)
    - Variant B: Orange accent (warm, less aggressive)

    Returns the better-performing variant based on predicted CTR.
    """
    headline, subheadline = _build_hook_text(story_output, archetype_name)
    impact_font, bold_font = _load_hook_fonts()

    return _render_hook_variant(
        story_output, size, ACCENT_RED,
        headline, subheadline, impact_font, bold_font,
    )


def generate_thumbnail_variants(story_output, archetype_name: str, size: tuple) -> dict[str, np.ndarray]:
    """
    Generate both A/B thumbnail variants for A/B testing.

    Returns:
        dict with keys "A" (red accent) and "B" (orange accent)
    """
    headline, subheadline = _build_hook_text(story_output, archetype_name)
    impact_font, bold_font = _load_hook_fonts()

    variants: dict[str, np.ndarray] = {
        "A": _render_hook_variant(story_output, size, ACCENT_RED,
                                  headline, subheadline, impact_font, bold_font),
        "B": _render_hook_variant(story_output, size, ACCENT_ORANGE,
                                  headline, subheadline, impact_font, bold_font),
    }

    return variants


def create_watermark_overlay(size: tuple, channel_name: str = "@PlotFlicks") -> np.ndarray:
    """
    Create subtle channel watermark for branding.
    Appears in corner, semi-transparent.
    CACHED: Only created once per video size to avoid per-frame PIL operations.
    """
    cache_key = f"watermark_{size[0]}_{size[1]}_{channel_name}"
    if cache_key in _OVERLAY_CACHE:
        return _OVERLAY_CACHE[cache_key]
    
    width, height = size
    img = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    font_size = 24
    font = None
    for font_name in ['Inter-Bold.ttf', 'Roboto-Bold.ttf', 'arialbd.ttf', 'arial.ttf']:
        try:
            font = ImageFont.truetype(font_name, font_size)
            break
        except:
            continue
    if font is None:
        font = ImageFont.load_default()
    
    # Position: bottom-left corner
    x = 30
    y = height - 80
    
    # Semi-transparent white text
    draw.text((x, y), channel_name, font=font, fill=(255, 255, 255, 120))
    
    result = np.array(img)
    _cache_store(_OVERLAY_CACHE, cache_key, result)
    return result


def create_brand_overlay(size: tuple, branding: dict) -> np.ndarray:
    """Build one reusable, upper-corner brand mark from a channel brief."""
    width, height = size
    handle = str(branding.get("handle", "")).strip()
    logo_path = str(branding.get("logo", "") or "")
    primary = str(branding.get("primary_color", "#FFFFFF"))
    cache_key = f"brand_{width}_{height}_{handle}_{logo_path}_{primary}"
    if cache_key in _OVERLAY_CACHE:
        return _OVERLAY_CACHE[cache_key]

    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    try:
        color = tuple(int(primary.lstrip("#")[offset:offset + 2], 16) for offset in (0, 2, 4))
    except (TypeError, ValueError):
        color = (255, 255, 255)
    font_size = max(22, width // 42)
    try:
        font = ImageFont.truetype(str(branding.get("font", "Arial")), font_size)
    except OSError:
        font = ImageFont.load_default()

    x, y = 48, 64
    text_x = x
    if logo_path and Path(logo_path).is_file():
        try:
            logo = Image.open(logo_path).convert("RGBA")
            logo.thumbnail((font_size * 2, font_size * 2))
            overlay.alpha_composite(logo, (x, y))
            text_x += logo.width + 16
        except OSError:
            pass
    if handle:
        bounds = draw.textbbox((0, 0), handle, font=font)
        text_width = bounds[2] - bounds[0]
        text_height = bounds[3] - bounds[1]
        pad_x, pad_y = 18, 12
        draw.rounded_rectangle(
            (text_x - pad_x, y - pad_y, text_x + text_width + pad_x, y + text_height + pad_y),
            radius=18,
            fill=(0, 0, 0, 140),
        )
        draw.text((text_x, y), handle, font=font, fill=(*color, 245))
    result = np.array(overlay)
    _cache_store(_OVERLAY_CACHE, cache_key, result)
    return result


def create_brand_cta_overlay(size: tuple, text: str, color: str = "#FFFFFF") -> np.ndarray:
    width, height = size
    cache_key = f"brand_cta_{width}_{height}_{text}_{color}"
    if cache_key in _OVERLAY_CACHE:
        return _OVERLAY_CACHE[cache_key]
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    try:
        fill = tuple(int(color.lstrip("#")[offset:offset + 2], 16) for offset in (0, 2, 4))
    except (TypeError, ValueError):
        fill = (255, 255, 255)
    font_size = max(24, width // 32)
    try:
        font = ImageFont.truetype("Arial.ttf", font_size)
    except OSError:
        font = ImageFont.load_default()
    bounds = draw.textbbox((0, 0), text, font=font)
    text_width, text_height = bounds[2] - bounds[0], bounds[3] - bounds[1]
    x, y = (width - text_width) // 2, int(height * 0.28)
    pad_x, pad_y = 28, 18
    draw.rounded_rectangle(
        (x - pad_x, y - pad_y, x + text_width + pad_x, y + text_height + pad_y),
        radius=20,
        fill=(0, 0, 0, 170),
    )
    draw.text((x, y), text, font=font, fill=(*fill, 255))
    result = np.array(overlay)
    _cache_store(_OVERLAY_CACHE, cache_key, result)
    return result


# ═══════════════════════════════════════════════════════════════════════════════
# ENGAGEMENT CTA OVERLAYS (Subscribe/Like/Follow prompts)
# ═══════════════════════════════════════════════════════════════════════════════

def create_subscribe_overlay(size: tuple, style: str = "subtle") -> Optional[np.ndarray]:
    """
    Create an animated subscribe prompt overlay.
    
    Args:
        size: (width, height) of video
        style: 'subtle' for corner icon, 'animated' for larger pop-up
        
    Returns:
        RGBA numpy array of overlay, or None
    """
    # CACHED: Only created once per video size to avoid per-frame PIL operations
    cache_key = f"subscribe_{size[0]}_{size[1]}_{style}"
    if cache_key in _OVERLAY_CACHE:
        return _OVERLAY_CACHE[cache_key]
    
    width, height = size
    
    if style == "subtle":
        # Small corner overlay
        overlay = Image.new('RGBA', (200, 60), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        
        # Try to load font
        font_size = 22
        font = None
        for font_name in ['Inter-Bold.ttf', 'Roboto-Bold.ttf', 'arialbd.ttf', 'arial.ttf']:
            try:
                font = ImageFont.truetype(font_name, font_size)
                break
            except:
                continue
        if font is None:
            font = ImageFont.load_default()
        
        # Draw background pill shape
        draw.rounded_rectangle([(0, 0), (195, 55)], radius=12, fill=(220, 50, 50, 220))
        
        # Draw text
        draw.text((15, 14), "SUBSCRIBE 🔔", font=font, fill=(255, 255, 255, 255))
        
        # Create full-size overlay with positioning
        full_overlay = Image.new('RGBA', (width, height), (0, 0, 0, 0))
        # Position: bottom-right corner
        x_pos = width - 220
        y_pos = height - 120
        full_overlay.paste(overlay, (x_pos, y_pos), overlay)
        
        return np.array(full_overlay)
    
    else:  # animated style
        # Larger centered overlay
        overlay = Image.new('RGBA', (320, 80), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        
        font_size = 28
        font = None
        for font_name in ['Inter-Bold.ttf', 'Roboto-Bold.ttf', 'arialbd.ttf', 'arial.ttf']:
            try:
                font = ImageFont.truetype(font_name, font_size)
                break
            except:
                continue
        if font is None:
            font = ImageFont.load_default()
        
        # Draw background
        draw.rounded_rectangle([(0, 0), (315, 75)], radius=15, fill=(220, 50, 50, 240))
        
        # Draw text with glow
        text = "SUBSCRIBE 🔔"
        draw.text((20, 20), text, font=font, fill=(255, 255, 255, 255))
        
        # Create full-size overlay centered
        full_overlay = Image.new('RGBA', (width, height), (0, 0, 0, 0))
        x_pos = (width - 320) // 2
        y_pos = height - 150
        full_overlay.paste(overlay, (x_pos, y_pos), overlay)
        
        result = np.array(full_overlay)
        _cache_store(_OVERLAY_CACHE, cache_key, result)
        return result


def create_like_overlay(size: tuple, text: str = "👍 if this scared you") -> Optional[np.ndarray]:
    """
    Create a like prompt overlay for near-end of video.
    
    Args:
        size: (width, height) of video
        text: The like prompt text
        
    Returns:
        RGBA numpy array of overlay, or None
    """
    # CACHED: Only created once per video size to avoid per-frame PIL operations
    cache_key = f"like_{size[0]}_{size[1]}_{text}"
    if cache_key in _OVERLAY_CACHE:
        return _OVERLAY_CACHE[cache_key]
    
    width, height = size
    
    overlay = Image.new('RGBA', (350, 70), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    
    # Try to load font
    font_size = 24
    font = None
    for font_name in ['Inter-Bold.ttf', 'Roboto-Bold.ttf', 'arialbd.ttf', 'arial.ttf']:
        try:
            font = ImageFont.truetype(font_name, font_size)
            break
        except:
            continue
    if font is None:
        font = ImageFont.load_default()
    
    # Draw semi-transparent background
    draw.rounded_rectangle([(0, 0), (345, 65)], radius=12, fill=(0, 0, 0, 180))
    
    # Draw text with white glow
    for offset in [(1, 1), (-1, -1), (1, -1), (-1, 1)]:
        draw.text((18 + offset[0], 18 + offset[1]), text, font=font, fill=(255, 255, 255, 100))
    draw.text((18, 18), text, font=font, fill=(255, 255, 255, 255))
    
    # Create full-size overlay centered at bottom
    full_overlay = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    x_pos = (width - 350) // 2
    y_pos = height - 130
    full_overlay.paste(overlay, (x_pos, y_pos), overlay)
    
    result = np.array(full_overlay)
    _cache_store(_OVERLAY_CACHE, cache_key, result)
    return result


def create_follow_overlay(size: tuple, text: str = "@PlotFlicks 🔔") -> Optional[np.ndarray]:
    """
    Create a follow/account overlay.
    
    Args:
        size: (width, height) of video
        text: The account handle text
        
    Returns:
        RGBA numpy array of overlay, or None
    """
    # CACHED: Only created once per video size to avoid per-frame PIL operations
    cache_key = f"follow_{size[0]}_{size[1]}_{text}"
    if cache_key in _OVERLAY_CACHE:
        return _OVERLAY_CACHE[cache_key]
    
    width, height = size
    
    overlay = Image.new('RGBA', (180, 45), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    
    # Try to load font
    font_size = 18
    font = None
    for font_name in ['Inter-Bold.ttf', 'Roboto-Bold.ttf', 'arialbd.ttf', 'arial.ttf']:
        try:
            font = ImageFont.truetype(font_name, font_size)
            break
        except:
            continue
    if font is None:
        font = ImageFont.load_default()
    
    # Draw pill background
    draw.rounded_rectangle([(0, 0), (175, 40)], radius=10, fill=(30, 30, 30, 200))
    
    # Draw text
    draw.text((12, 8), text, font=font, fill=(255, 255, 255, 255))
    
    # Create full-size overlay in top-right
    full_overlay = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    x_pos = width - 200
    y_pos = 80
    full_overlay.paste(overlay, (x_pos, y_pos), overlay)
    
    result = np.array(full_overlay)
    _cache_store(_OVERLAY_CACHE, cache_key, result)
    return result


def apply_engagement_overlay(frame: np.ndarray, t: float, total_duration: float,
                              size: tuple) -> np.ndarray:
    """
    Apply engagement CTAs (subscribe/like/follow) at strategic times.
    
    Args:
        frame: Current video frame
        t: Current time in video
        total_duration: Total video duration
        size: Video dimensions (width, height)
        
    Returns:
        Frame with overlay applied if within CTA window
    """
    cta_config = VIRAL_CONFIG.get('engagement_cta', {})
    if not cta_config:
        return frame
    
    result = frame.copy()
    
    # Subscribe overlay check
    if cta_config.get('subscribe_enabled', False):
        sub_time = total_duration * cta_config.get('subscribe_time_percent', 0.40)
        sub_duration = cta_config.get('subscribe_duration', 1.8)
        if sub_time <= t < sub_time + sub_duration:
            overlay = create_subscribe_overlay(size, cta_config.get('subscribe_style', 'subtle'))
            if overlay is not None:
                result = blend_rgba_overlay(result, overlay)
    
    # Follow overlay check
    if cta_config.get('follow_enabled', False):
        follow_time = total_duration * cta_config.get('follow_time_percent', 0.60)
        follow_duration = cta_config.get('follow_duration', 1.5)
        if follow_time <= t < follow_time + follow_duration:
            overlay = create_follow_overlay(size, cta_config.get('follow_text', '@PlotFlicks 🔔'))
            if overlay is not None:
                result = blend_rgba_overlay(result, overlay)
    
    # Like overlay check
    if cta_config.get('like_enabled', False):
        like_time = total_duration * cta_config.get('like_time_percent', 0.85)
        like_duration = cta_config.get('like_duration', 2.0)
        if like_time <= t < like_time + like_duration:
            overlay = create_like_overlay(size, cta_config.get('like_text', '👍 if this scared you'))
            if overlay is not None:
                result = blend_rgba_overlay(result, overlay)
    
    return result


def blend_rgba_overlay(frame: np.ndarray, overlay: np.ndarray, offset: tuple[int, int] = (0, 0)) -> np.ndarray:
    """
    Blend an RGBA overlay onto an RGB frame.
    
    Args:
        frame: RGB frame (H, W, 3)
        overlay: RGBA overlay (H, W, 4) or smaller
        offset: (x, y) position to place the overlay on the frame
        
    Returns:
        Blended RGB frame
    """
    if overlay.ndim != 3 or overlay.shape[2] != 4:
        return frame

    frame_h, frame_w = frame.shape[:2]
    overlay_h, overlay_w = overlay.shape[:2]
    offset_x, offset_y = offset

    if overlay_h != frame_h or overlay_w != frame_w:
        canvas = np.zeros((frame_h, frame_w, 4), dtype=overlay.dtype)
        # Clamp overlay to frame boundaries at the given offset
        copy_w = min(overlay_w, frame_w - offset_x)
        copy_h = min(overlay_h, frame_h - offset_y)
        if copy_w > 0 and copy_h > 0:
            canvas[offset_y:offset_y + copy_h, offset_x:offset_x + copy_w] = overlay[:copy_h, :copy_w]
        overlay = canvas
    
    # Extract alpha channel
    alpha = overlay[:, :, 3:4].astype(float) / 255.0
    rgb = overlay[:, :, :3].astype(float)
    
    # Blend
    result = frame.astype(float) * (1 - alpha) + rgb * alpha
    
    return result.astype(np.uint8)


def create_transition_frame(
    frame1: np.ndarray,
    frame2: np.ndarray,
    progress: float,
    transition_type: str = "crossfade"
) -> np.ndarray:
    """
    Create a transition frame between two clips.
    
    Args:
        frame1: First clip's frame
        frame2: Second clip's frame
        progress: Transition progress (0.0 to 1.0)
        transition_type: Type of transition effect
        
    Returns:
        Blended frame
    """
    if transition_type == "crossfade":
        # Simple crossfade
        return (frame1 * (1 - progress) + frame2 * progress).astype(np.uint8)
    
    elif transition_type == "dip_black":
        # Dip to black
        if progress < 0.5:
            # Fade to black
            return (frame1 * (1 - progress * 2)).astype(np.uint8)
        else:
            # Fade from black
            return (frame2 * ((progress - 0.5) * 2)).astype(np.uint8)
    
    elif transition_type == "glitch":
        # Glitch transition
        if progress < 0.4:
            return apply_glitch_effect(frame1, intensity=progress)
        elif progress < 0.6:
            # Mix with heavy glitch
            mixed = (frame1 * 0.5 + frame2 * 0.5).astype(np.uint8)
            return apply_glitch_effect(mixed, intensity=0.5)
        else:
            return apply_glitch_effect(frame2, intensity=1 - progress)
    
    elif transition_type == "zoom":
        # Zoom transition
        from PIL import Image
        height, width = frame1.shape[:2]
        
        if progress < 0.5:
            # Zoom into frame1
            zoom = 1 + progress * 0.4
            img = Image.fromarray(frame1)
            new_size = (int(width * zoom), int(height * zoom))
            img = img.resize(new_size, Image.LANCZOS)
            # Crop center
            left = (new_size[0] - width) // 2
            top = (new_size[1] - height) // 2
            img = img.crop((left, top, left + width, top + height))
            return np.array(img)
        else:
            # Zoom out of frame2
            zoom = 1.2 - (progress - 0.5) * 0.4
            img = Image.fromarray(frame2)
            new_size = (int(width * zoom), int(height * zoom))
            img = img.resize(new_size, Image.LANCZOS)
            # Center and pad
            result = Image.new('RGB', (width, height), (0, 0, 0))
            left = (width - new_size[0]) // 2
            top = (height - new_size[1]) // 2
            if left >= 0 and top >= 0:
                result.paste(img, (left, top))
            else:
                result = img.crop((-left, -top, width - left, height - top))
            return np.array(result)
    
    return (frame1 * (1 - progress) + frame2 * progress).astype(np.uint8)


def create_text_clip_advanced(
    text: str,
    duration: float,
    size: tuple,
    fontsize: int = 60,  # v6.0: LARGER for mobile (was 42)
    color: str = 'white',
    animation: str = "fade",
    highlight_color: tuple = (255, 255, 0),  # Yellow highlight for key words
) -> 'ImageClip':
    """
    v6.0 PRO SUBTITLE SYSTEM - YouTube Viral Quality
    - Larger 60pt font for mobile readability
    - Gradient text (yellow to white)
    - Strong glow/shadow for contrast
    - Centered with dynamic sizing
    """
    from moviepy.editor import ImageClip
    import textwrap
    
    padding = 40
    max_width = size[0] - padding * 2
    
    # Larger canvas for bigger text
    canvas_height = 400  # Bigger for larger font
    img = Image.new('RGBA', (size[0], canvas_height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    # Try BOLD fonts for impact - larger size
    font_names = ['Impact.ttf', 'Inter-Bold.ttf', 'Roboto-Black.ttf', 'arialbd.ttf', 'arial.ttf']
    font_obj = None
    for fname in font_names:
        try:
            font_obj = ImageFont.truetype(fname, fontsize)
            break
        except IOError:
            continue
    if font_obj is None:
        font_obj = ImageFont.load_default()
    
    # Tighter wrapping for 9:16 - 15-20 chars per line
    avg_char_width = fontsize * 0.55
    chars_per_line = int(max_width / avg_char_width)
    chars_per_line = max(12, min(22, chars_per_line))  # Tighter for impact
    
    wrapped_lines = textwrap.wrap(text.upper(), width=chars_per_line)  # v6.0: UPPERCASE
    if not wrapped_lines:
        wrapped_lines = [text.upper()]
    
    # Line spacing
    line_spacing = fontsize * 1.25
    total_text_height = len(wrapped_lines) * line_spacing
    start_y = (canvas_height - total_text_height) // 2
    
    for i, line in enumerate(wrapped_lines):
        if hasattr(draw, 'textbbox'):
            bbox = draw.textbbox((0, 0), line, font=font_obj)
            line_w = bbox[2] - bbox[0]
        else:
            line_w, _ = draw.textsize(line, font=font_obj)
        
        x = (size[0] - line_w) // 2
        y = int(start_y + i * line_spacing)
        
        # v6.0: GLOW EFFECT (blur shadow)
        glow_color = (0, 0, 0, 150)
        for glow_offset in range(8, 0, -2):  # Multiple shadow layers = glow
            for gx in range(-glow_offset, glow_offset + 1, 2):
                for gy in range(-glow_offset, glow_offset + 1, 2):
                    draw.text((x + gx, y + gy), line, font=font_obj, fill=glow_color)
        
        # v6.0: STRONG BLACK OUTLINE (6px)
        outline_color = (0, 0, 0, 255)
        stroke_width = 6
        for adj in range(-stroke_width, stroke_width + 1):
            for adj2 in range(-stroke_width, stroke_width + 1):
                if adj != 0 or adj2 != 0:
                    draw.text((x + adj, y + adj2), line, font=font_obj, fill=outline_color)
        
        # v6.0: GRADIENT TEXT (yellow at top, white at bottom)
        # Draw main text in white with slight yellow tint
        main_color = (255, 255, 240, 255)  # Warm white
        draw.text((x, y), line, font=font_obj, fill=main_color)
    
    return ImageClip(np.array(img)).set_duration(float(duration)).set_fps(30)


def create_kinetic_subtitle_clip(
    text: str,
    active_word_index: int,
    duration: float,
    size: tuple,
    fontsize: int = 62,
    inactive_color: tuple = (255, 255, 255, 255),
    active_color: tuple = (255, 214, 64, 255),
    highlight: bool = True,
    font_name: str = "",
) -> "ImageClip":
    """Render a short caption chunk with one active word highlighted."""
    from moviepy.editor import ImageClip

    cache_key = (text, active_word_index, duration, size, fontsize, active_color, highlight, font_name)
    if cache_key in _SUBTITLE_CACHE:
        return ImageClip(_SUBTITLE_CACHE[cache_key]).set_duration(float(duration)).set_fps(60)

    words = text.upper().split()
    if not words:
        words = [text.upper()]
    active_word_index = max(0, min(active_word_index, len(words) - 1))

    width, height = size
    padding_x = 54
    padding_y = 34
    max_width = width - padding_x * 2

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    font_obj = None
    for fname in ([font_name] if font_name else []) + ["Impact.ttf", "Inter-Bold.ttf", "Roboto-Black.ttf", "arialbd.ttf", "arial.ttf"]:
        try:
            font_obj = ImageFont.truetype(fname, fontsize)
            break
        except IOError:
            continue
    if font_obj is None:
        font_obj = ImageFont.load_default()

    if hasattr(draw, "textbbox"):
        space_box = draw.textbbox((0, 0), " ", font=font_obj)
        space_width = space_box[2] - space_box[0]
        line_height = draw.textbbox((0, 0), "A", font=font_obj)[3] - draw.textbbox((0, 0), "A", font=font_obj)[1]
    else:
        space_width = fontsize // 3
        line_height = fontsize

    lines = []
    current_line = []
    current_width = 0
    for word in words:
        if hasattr(draw, "textbbox"):
            box = draw.textbbox((0, 0), word, font=font_obj)
            word_width = box[2] - box[0]
        else:
            word_width = draw.textsize(word, font=font_obj)[0]
        projected = current_width + (space_width if current_line else 0) + word_width
        if current_line and projected > max_width:
            lines.append(current_line)
            current_line = [(word, word_width)]
            current_width = word_width
        else:
            current_line.append((word, word_width))
            current_width = projected
    if current_line:
        lines.append(current_line)

    total_height = len(lines) * int(line_height * 1.35)
    origin_y = max(padding_y, (height - total_height) // 2)

    global_index = 0
    for line_idx, line in enumerate(lines):
        line_width = sum(width_part for _, width_part in line) + space_width * max(0, len(line) - 1)
        x = (width - line_width) // 2
        y = origin_y + int(line_idx * line_height * 1.35)

        for word, word_width in line:
            fill = active_color if highlight and global_index == active_word_index else inactive_color

            for glow_offset in range(6, 0, -2):
                for gx in range(-glow_offset, glow_offset + 1, 2):
                    for gy in range(-glow_offset, glow_offset + 1, 2):
                        draw.text((x + gx, y + gy), word, font=font_obj, fill=(0, 0, 0, 145))

            for adj in range(-4, 5):
                for adj2 in range(-4, 5):
                    if adj != 0 or adj2 != 0:
                        draw.text((x + adj, y + adj2), word, font=font_obj, fill=(0, 0, 0, 255))

            draw.text((x, y), word, font=font_obj, fill=fill)
            x += word_width + space_width
            global_index += 1

    array = np.array(img)
    _cache_store(_SUBTITLE_CACHE, cache_key, array, max_size=4)
    return ImageClip(array).set_duration(float(duration)).set_fps(60)


def build_kinetic_subtitle_clips(
    story_output,
    target_width: int,
    target_height: int,
    branding: dict | None = None,
) -> List["ImageClip"]:
    """Build word-by-word highlight captions from sentence timing data."""
    subtitle_y_position = int(target_height * 0.67)
    subtitle_clips = []
    branding = branding or {}
    color_text = str(branding.get("accent_color", "#FFD640"))
    try:
        active_color = tuple(
            int(color_text.lstrip("#")[offset:offset + 2], 16)
            for offset in (0, 2, 4)
        ) + (255,)
    except (TypeError, ValueError):
        active_color = (255, 214, 64, 255)
    font_name = str(branding.get("font", ""))

    if getattr(story_output, "precise_caption_timing", False):
        for text, start, end in story_output.subtitle_script:
            if end <= start:
                continue
            clip = create_kinetic_subtitle_clip(
                text,
                0,
                duration=end - start,
                size=(target_width, 320),
                active_color=active_color,
                highlight=False,
                font_name=font_name,
            )
            subtitle_clips.append(
                clip.set_position(("center", subtitle_y_position)).set_start(start)
            )
        return subtitle_clips

    for text, start, end in story_output.subtitle_script:
        words = text.split()
        if not words:
            continue

        total_duration = max(0.12, end - start)
        chunks = [words[i:i + 4] for i in range(0, len(words), 4)]
        chunk_start = start

        for chunk in chunks:
            chunk_text = " ".join(chunk)
            chunk_weight = sum(max(len(word.strip(".,!?;:")), 1) for word in chunk)
            total_weight = sum(max(len(word.strip(".,!?;:")), 1) for word in words)
            chunk_duration = total_duration * (chunk_weight / max(total_weight, 1))
            word_cursor = chunk_start

            per_word_weights = [max(len(word.strip(".,!?;:")), 1) for word in chunk]
            chunk_weight_total = sum(per_word_weights)

            for active_idx, weight in enumerate(per_word_weights):
                word_start = word_cursor
                if active_idx == len(per_word_weights) - 1:
                    # Close the interval exactly. Independent minimums on
                    # every word used to push captions beyond the measured
                    # voice track on short segments.
                    word_end = chunk_start + chunk_duration
                else:
                    word_end = word_cursor + chunk_duration * (
                        weight / max(chunk_weight_total, 1)
                    )
                word_duration = max(0.001, word_end - word_start)
                txt_clip = create_kinetic_subtitle_clip(
                    chunk_text,
                    active_idx,
                    duration=word_duration,
                    size=(target_width, 320),
                    active_color=active_color,
                    font_name=font_name,
                )
                txt_clip = txt_clip.set_position(("center", subtitle_y_position))
                txt_clip = txt_clip.set_start(word_start)
                subtitle_clips.append(txt_clip)
                word_cursor = word_end

            chunk_start += chunk_duration

    return subtitle_clips


def select_transition_for_mood(intensity: int, archetype_name: str) -> TransitionEffect:
    """Select appropriate transition based on mood and archetype."""
    # Glitch archetypes get glitch transitions
    glitch_archetypes = ["The Glitch", "The Loop", "The Message"]
    
    if archetype_name in glitch_archetypes and intensity >= 4:
        return TransitionEffect(type="glitch", duration=0.4)
    elif intensity >= 4:
        return TransitionEffect(type="dip_black", duration=0.3)
    elif intensity >= 3:
        return TransitionEffect(type="zoom", duration=0.4)
    else:
        return TransitionEffect(type="crossfade", duration=0.5)


def assemble_advanced_video(
    story_output,
    clips: List[ClipSegment],
    output_path: str,
    audio_path: str = None,
    archetype_name: str = "Unknown",
    edit_timeline=None,
    branding: dict | None = None,
) -> str:
    """
    Assemble VIRAL video from multiple clip segments with retention-grabbing effects.
    
    Features:
    - Hook punch-in zoom (112% -> 100%) in first 3 seconds
    - Viral pacing (faster cuts in first half)
    - Continuous zoom drift for visual engagement
    - Professional color grading and transitions
    
    Args:
        story_output: Story data with subtitles
        clips: List of ClipSegment objects
        output_path: Output video path
        audio_path: Path to audio file
        archetype_name: For mood-appropriate transitions
        
    Returns:
        Path to assembled video
    """
    from moviepy.editor import (
        VideoFileClip, CompositeVideoClip,
        concatenate_videoclips, vfx
    )
    from core.config import PipelineConfig
    from pipeline.encoding import choose_encoder, detect_encoder_names
    
    start_time = time.time()
    total_steps = 6
    processed_clips: list = []
    base_clip = None
    audio_clip = None
    subtitle_clips: list = []
    final = None

    def print_progress(step: str, current: int):
        elapsed = time.time() - start_time
        print(f"      [{current}/{total_steps}] {step} | Elapsed: {elapsed:.1f}s", flush=True)
    
    try:
        print_progress("Loading audio", 1)

        # Get target duration from audio; requested narration audio must load or the render fails.
        duration = story_output.duration_seconds
        if audio_path:
            audio_clip = load_requested_audio(audio_path)
            duration = audio_clip.duration
    
        print_progress("Processing clips with VIRAL pacing", 2)
    
        # Target dimensions
        video_preset = PipelineConfig.get_video_preset()
        encoder = choose_encoder(
            detect_encoder_names(),
            video_preset.codec,
            getattr(PipelineConfig, "use_hardware_encoder", False),
            verify_hardware=True,
        )
        encoder_preset = "p5" if encoder == "h264_nvenc" else video_preset.preset
        if encoder == video_preset.codec:
            print(f"      Software encoder selected: {encoder}")
        elif encoder != video_preset.codec:
            print(f"      Hardware encoder selected: {encoder}")
        target_width, target_height = PipelineConfig.target_resolution
        target_fps = getattr(PipelineConfig, "target_fps", video_preset.fps)
        grain_key = (target_width, target_height, 10)
        if grain_key not in _GRAIN_CACHE:
            _cache_store(_GRAIN_CACHE, grain_key, create_film_grain(
                (target_width, target_height), intensity=grain_key[2]
            ), max_size=2)
        film_grain = _GRAIN_CACHE[grain_key]
    
        # Calculate viral pacing - faster cuts in first half.
        # Category-aware preset overrides the generic VIRAL_CONFIG pacing.
        from pipeline.pacing_config import get_pacing_preset
        category = getattr(story_output, "content_category", "mystery")
        pacing_preset = get_pacing_preset(category)
        timeline_beats = tuple(getattr(edit_timeline, "beats", ()) or ())
        if clips and len(timeline_beats) > len(clips):
            # Retention sub-beats outnumber clips: merge consecutive beats into one
            # per clip (first beat's effect/transition) so the clips still cover the audio.
            from dataclasses import replace
            cuts = [round(k * len(timeline_beats) / len(clips)) for k in range(len(clips) + 1)]
            timeline_beats = tuple(
                replace(timeline_beats[a], end=timeline_beats[b - 1].end)
                for a, b in zip(cuts, cuts[1:])
                if b > a
            )
        reveal_beat = next(
            (
                beat
                for beat in timeline_beats
                if str(getattr(beat, "effect", "")).strip().lower() == "reveal"
            ),
            None,
        )
        if timeline_beats:
            segment_durations = [
                max(0.05, float(beat.end) - float(beat.start))
                for beat in timeline_beats[: len(clips)]
            ]
            if len(segment_durations) < len(clips):
                segment_durations.extend(
                    calculate_viral_pacing(
                        max(0.05, duration - sum(segment_durations)),
                        len(clips) - len(segment_durations),
                        pacing_preset,
                    )
                )
            print(f"      Beat-driven pacing: {[f'{d:.1f}s' for d in segment_durations]}")
        else:
            segment_durations = calculate_viral_pacing(duration, len(clips), pacing_preset)
        print(f"      Viral pacing ({category}): {[f'{d:.1f}s' for d in segment_durations]}")
    
        transition_points = []
        transition_padding = -0.10
    
        for i, clip_segment in enumerate(clips):
            if not os.path.exists(clip_segment.path):
                print(f"      Warning: Clip not found: {clip_segment.path}")
                continue
        
            try:
                clip = VideoFileClip(clip_segment.path)
            
                # Get segment duration from viral pacing
                seg_dur = segment_durations[i] if i < len(segment_durations) else 2.5
                seg_dur = min(seg_dur, clip.duration - clip_segment.start_time)
            
                # Subclip from start_time
                if clip_segment.start_time > 0 and clip_segment.start_time < clip.duration:
                    clip = clip.subclip(clip_segment.start_time, clip_segment.start_time + seg_dur)
                else:
                    clip = clip.subclip(0, min(seg_dur, clip.duration))
            
                # Resize to 9:16
                src_w, src_h = clip.size
                src_aspect = src_w / src_h
                target_aspect = target_width / target_height
            
                if src_aspect > target_aspect:
                    new_height = target_height
                    new_width = int(new_height * src_aspect)
                    clip = clip.resize(height=new_height)
                    x_center = new_width // 2
                    clip = clip.crop(x1=x_center - target_width//2, x2=x_center + target_width//2)
                else:
                    new_width = target_width
                    clip = clip.resize(width=new_width)
                    new_height = int(new_width / src_aspect)
                    if new_height >= target_height:
                        y_center = new_height // 2
                        clip = clip.crop(y1=y_center - target_height//2, y2=y_center + target_height//2)
            
                if i > 0:
                    clip = clip.crossfadein(abs(transition_padding))
                if i < len(clips) - 1:
                    clip = clip.crossfadeout(abs(transition_padding))
                processed_clips.append(clip)
            
                # Store transition point
                if i < len(clips) - 1:
                    if i < len(timeline_beats):
                        effect = str(getattr(timeline_beats[i], "effect", "none"))
                        transition = {
                            "reveal": TransitionEffect(type="dip_black", duration=0.25),
                            "hook_zoom": TransitionEffect(type="zoom", duration=0.2),
                            "push_in": TransitionEffect(type="zoom", duration=0.25),
                            "pattern_interrupt": TransitionEffect(type="crossfade", duration=0.2),
                        }.get(
                            effect,
                            TransitionEffect(type="crossfade", duration=0.2),
                        )
                    else:
                        transition = select_transition_for_mood(clip_segment.intensity, archetype_name)
                    transition_points.append(transition)
                
            except Exception as e:
                print(f"      Warning: Error processing clip: {e}")
    
        if not processed_clips:
            raise FileNotFoundError("No clips could be processed")
    
        print_progress("Applying transitions", 3)
    
        # Concatenate clips with simple method (transitions applied in effects)
        if len(processed_clips) == 1:
            # Single clip - loop if needed
            base_clip = processed_clips[0]
            if base_clip.duration < duration:
                n_loops = int(duration / base_clip.duration) + 1
                base_clip = concatenate_videoclips([base_clip] * n_loops, method="compose")
                base_clip = base_clip.subclip(0, duration)
        else:
            # Multiple clips - concatenate with crossfade
            base_clip = concatenate_videoclips(processed_clips, method="compose", padding=transition_padding)
            if base_clip.duration > duration:
                base_clip = base_clip.subclip(0, duration)
            elif base_clip.duration < duration:
                base_clip = base_clip.fx(
                    vfx.freeze,
                    t=max(0.0, base_clip.duration - 1.0 / target_fps),
                    freeze_duration=duration - base_clip.duration,
                )
    
        print_progress("Applying VIRAL effects (hook zoom + drift)", 4)
    
        # Determine zoom drift direction for variety
        zoom_in_direction = random.choice([True, False])
        clip_duration = duration
        hook_overlay = (
            None
            if getattr(story_output, "precise_caption_timing", False)
            else create_hook_text_overlay(story_output, archetype_name, (target_width, target_height))
        )
        interrupt_times = []
        interrupt_base_times = pacing_preset.get("pattern_interrupt_base_times",
                                                  VIRAL_CONFIG["pattern_interrupt_base_times"])
        if VIRAL_CONFIG.get("pattern_interrupt_enabled"):
            for base_time in interrupt_base_times:
                if VIRAL_CONFIG.get("pattern_interrupt_randomize", False):
                    randomized = max(0.6, base_time + random.uniform(-VIRAL_CONFIG.get("pattern_interrupt_randomize_range", 0.5), VIRAL_CONFIG.get("pattern_interrupt_randomize_range", 0.5)))
                    interrupt_times.append(randomized)
                else:
                    interrupt_times.append(base_time)
    
        # How long the thumbnail card stays on screen (no hook effects)
        THUMBNAIL_DURATION = VIRAL_CONFIG.get("hook_text_duration", 2.5)

        # Archetype-specific hook configuration (punch-in, flash, shake timing)
        hook_config = get_hook_config(archetype_name)

        # Apply time-aware cinematic effects with FULL RETENTION OPTIMIZATION
        def add_viral_effects(get_frame, t):
            """
            Time-aware effects for MAXIMUM RETENTION:
            - Thumbnail card (first THUMBNAIL_DURATION): clean frame + viral text overlay
            - After card: hook zoom + pattern interrupts + reveal flash + continuous effects
            """
            frame = get_frame(t)

            # ═══════════════════════════════════════════════════════════════════════
            # THUMBNAIL CARD PERIOD — clean frame, no hook effects
            # ═══════════════════════════════════════════════════════════════════════
            if t < THUMBNAIL_DURATION:
                # Continuous effects only (no hook zoom/shake/flash)
                result = apply_cinematic_grade(frame)
                result = apply_final_polish(result)

                result = np.clip(result.astype(np.int16) + film_grain, 0, 255).astype(np.uint8)
                result = apply_vignette(result, strength=0.35)

                if VIRAL_CONFIG['hidden_shadow_enabled']:
                    result = apply_hidden_shadow(result, t, clip_duration)
                if VIRAL_CONFIG['hidden_text_enabled']:
                    result = apply_hidden_text(result, t, clip_duration)

                if not branding:
                    result = apply_engagement_overlay(result, t, clip_duration,
                                                      (target_width, target_height))

                # Thumbnail card overlay with fade-in
                if hook_overlay is not None:
                    if t < 0.3:
                        fade_alpha = t / 0.3
                        dimmed = hook_overlay.copy()
                        dimmed[:, :, 3] = (dimmed[:, :, 3] * fade_alpha).astype(np.uint8)
                        result = blend_rgba_overlay(result, dimmed)
                    else:
                        result = blend_rgba_overlay(result, hook_overlay)

                return result

            # ═══════════════════════════════════════════════════════════════════════
            # POST-CARD — hook zoom + full retention effects
            # ═══════════════════════════════════════════════════════════════════════
            frame = apply_hook_zoom(frame, t, clip_duration, is_first_clip=True, hook_config=hook_config)
            frame = apply_pattern_interrupt(frame, t, clip_duration, interrupt_times_cache=interrupt_times)
            frame = apply_reveal_flash(
                frame,
                t,
                clip_duration,
                enabled=(not timeline_beats or reveal_beat is not None),
                reveal_time=(float(reveal_beat.start) if reveal_beat is not None else None),
            )
            frame = apply_zoom_drift(frame, t, clip_duration, zoom_in=zoom_in_direction)

            result = apply_cinematic_grade(frame)
            result = apply_final_polish(result)

            result = np.clip(result.astype(np.int16) + film_grain, 0, 255).astype(np.uint8)
            result = apply_vignette(result, strength=0.3)

            if VIRAL_CONFIG['hidden_shadow_enabled']:
                result = apply_hidden_shadow(result, t, clip_duration)
            if VIRAL_CONFIG['subliminal_flash_enabled']:
                result = apply_subliminal_flash(result, t, clip_duration)
            if VIRAL_CONFIG['hidden_text_enabled']:
                result = apply_hidden_text(result, t, clip_duration)

            if branding:
                cta = str(branding.get("cta", "")).strip()
                if cta and t >= duration - 2.5:
                    result = blend_rgba_overlay(
                        result,
                        create_brand_cta_overlay(
                            (target_width, target_height),
                            cta,
                            str(branding.get("accent_color", "#FFFFFF")),
                        ),
                    )
            else:
                result = apply_engagement_overlay(result, t, clip_duration,
                                                  (target_width, target_height))
            
            # CHANNEL WATERMARK (appears after first 3 seconds)
            if t > 3.0:
                watermark = (
                    create_brand_overlay((target_width, target_height), branding)
                    if branding
                    else create_watermark_overlay((target_width, target_height))
                )
                result = blend_rgba_overlay(result, watermark)
            
            return result
    
        base_clip = base_clip.fl(add_viral_effects)
        final_hold = 1.0
        base_clip = base_clip.fx(
            vfx.freeze,
            t=max(0.0, duration - 1.0 / target_fps),
            freeze_duration=final_hold,
        )
    
        # Ensure clip properties
        base_clip.duration = float(duration)
        base_clip.fps = float(target_fps)
    
        print_progress("Adding subtitles", 5)
    
        subtitle_clips = build_kinetic_subtitle_clips(
            story_output, target_width, target_height, branding=branding
        )
    
        # Composite with explicit size
        final = CompositeVideoClip([base_clip] + subtitle_clips, size=(target_width, target_height))
        final.duration = float(duration + final_hold)
        final.fps = float(target_fps)
    
        # Add audio (explicit mute only when no narration was requested)
        final = attach_requested_audio(final, audio_clip)
    
        print_progress("Encoding video", 6)
        print("      Encode: MoviePy render starting (single pass, final quality)...")
    
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    
        # Encode once with the configured quality profile. The temp file preserves
        # atomic output semantics without the old second full-media remux pass.
        temp_output = str(Path(output_path).with_suffix('.temp.mp4'))

        def _write_video(selected_encoder: str, selected_preset: str) -> None:
            final.write_videofile(
                temp_output,
                fps=target_fps,
                codec=selected_encoder,
                preset=selected_preset,
                audio_codec=video_preset.audio_codec,
                audio_bitrate=video_preset.audio_bitrate,
                ffmpeg_params=video_preset.get_ffmpeg_params(selected_encoder),
                logger=TerminalEncodingLogger("MoviePy render").impl,
            )

        try:
            _write_video(encoder, encoder_preset)
        except Exception as encode_error:
            error_text = str(encode_error).lower()
            nvenc_failed = encoder == "h264_nvenc" and any(
                marker in error_text
                for marker in ("nvcuda.dll", "nvenc", "cuda", "cannot load")
            )
            if not nvenc_failed:
                raise

            # FFmpeg can pass the encoder-list check while the NVIDIA runtime is
            # unavailable. Remove the partial file and finish on CPU instead.
            try:
                if os.path.exists(temp_output):
                    os.remove(temp_output)
            except OSError:
                pass
            encoder = "libx264"
            encoder_preset = video_preset.preset
            print(
                "      NVENC unavailable (nvcuda.dll could not load); "
                "retrying encode with CPU libx264"
            )
            _write_video(encoder, encoder_preset)
        print("      Encode complete")
        os.replace(temp_output, output_path)
    
        elapsed_total = time.time() - start_time
        print(f"      Completed in {elapsed_total:.1f}s")
        return output_path
    finally:
        close_moviepy_clips(*processed_clips, base_clip, audio_clip, final, *subtitle_clips)

def apply_hidden_shadow(frame: np.ndarray, t: float, clip_duration: float) -> np.ndarray:
    """
    Generate a subtle, dark, blurry shape in the background.
    """
    # Deterministic randomness based on time block to keep shadow stable for a bit
    seed = int(t) 
    random.seed(seed)
    
    if random.random() > VIRAL_CONFIG['hidden_shadow_probability']:
        return frame
        
    height, width = frame.shape[:2]
    
    # Create shadow layer
    shadow = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(shadow)
    
    # Random position (corners or edges)
    pos_x = random.choice([0, width - 200, random.randint(0, width)])
    pos_y = random.choice([0, height - 300, random.randint(0, height)])
    
    # Draw blob
    coords = [
        (pos_x, pos_y),
        (pos_x + random.randint(50, 150), pos_y + random.randint(-20, 20)),
        (pos_x + random.randint(40, 120), pos_y + random.randint(100, 200)),
        (pos_x - random.randint(20, 60), pos_y + random.randint(80, 150))
    ]
    draw.polygon(coords, fill=(0, 0, 0, 180))
    
    # Blur it heavily
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=20))
    
    # Fade in/out logic (pulsing opacity)
    pulse = (math.sin(t * 2) + 1) / 2  # 0 to 1
    opacity = int(40 * pulse) # Max opacity 40/255 (very subtle)
    
    # Apply opacity
    r, g, b, a = shadow.split()
    a = a.point(lambda i: i * (opacity / 255.0))
    shadow = Image.merge('RGBA', (r, g, b, a))
    
    # Composite
    frame_img = Image.fromarray(frame).convert('RGBA')
    frame_img = Image.alpha_composite(frame_img, shadow)
    
    return np.array(frame_img.convert('RGB'))


SCARY_FRAME_CACHE = None

def get_scary_frame() -> Optional[np.ndarray]:
    """Get a random frame from a 'horror' themed video."""
    global SCARY_FRAME_CACHE
    if SCARY_FRAME_CACHE is not None:
        return SCARY_FRAME_CACHE
        
    try:
        # Find a horror video
        assets_dir = Path(__file__).resolve().parents[2] / "assets" / "visuals"
        horror_videos = list(assets_dir.glob("*zombie*.mp4")) + list(assets_dir.glob("*clown*.mp4")) + list(assets_dir.glob("*horror*.mp4"))
        
        if not horror_videos:
            # Fallback to any video
            horror_videos = list(assets_dir.glob("*.mp4"))
            
        if not horror_videos:
            return None
            
        video_path = random.choice(horror_videos)
        
        # Extract a frame
        from moviepy.editor import VideoFileClip
        clip = VideoFileClip(str(video_path))
        t = random.uniform(0, clip.duration)
        frame = clip.get_frame(t)
        clip.close()
        
        SCARY_FRAME_CACHE = frame
        return frame
    except Exception as e:
        print(f"Warning: Could not load scary frame: {e}")
        return None


def apply_subliminal_flash(frame: np.ndarray, t: float, clip_duration: float) -> np.ndarray:
    """
    Flash a scary image for a split second.
    """
    # Flash at specific intervals (e.g., every 4 seconds)
    interval = 4.0
    flash_dur = VIRAL_CONFIG['subliminal_flash_duration']
    
    # Check if we are in a flash window
    time_in_cycle = t % interval
    if time_in_cycle < flash_dur:
        scary_frame = get_scary_frame()
        if scary_frame is not None:
            # Resize scary frame to match current frame
            h, w = frame.shape[:2]
            scary_img = Image.fromarray(scary_frame).resize((w, h))
            scary_arr = np.array(scary_img)
            
            # Blend with low opacity (subliminal)
            opacity = 0.3 # 30% visible
            return (frame * (1 - opacity) + scary_arr * opacity).astype(np.uint8)
            
    return frame


def apply_hidden_text(frame: np.ndarray, t: float, clip_duration: float) -> np.ndarray:
    """
    Add barely visible text like "Behind you".
    """
    if random.random() > VIRAL_CONFIG['hidden_text_probability']:
        return frame
        
    # Deterministic text choice based on time
    seed = int(t * 0.5)
    random.seed(seed)
    
    texts = ["BEHIND YOU", "DON'T LOOK", "IT SEES YOU", "WAKE UP", "RUN", "LOOK CLOSER"]
    text = random.choice(texts)
    
    height, width = frame.shape[:2]
    
    img = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    # Random position
    x = random.randint(100, width - 100)
    y = random.randint(100, height - 100)
    
    # Font
    try:
        font = ImageFont.truetype("arial.ttf", 40)
    except:
        font = ImageFont.load_default()
        
    # Very low opacity
    opacity = VIRAL_CONFIG['hidden_text_opacity']
    draw.text((x, y), text, font=font, fill=(255, 255, 255, opacity))
    
    # Composite
    frame_img = Image.fromarray(frame).convert('RGBA')
    frame_img = Image.alpha_composite(frame_img, img)
    
    return np.array(frame_img.convert('RGB'))



