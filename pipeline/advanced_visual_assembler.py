"""
Advanced Visual Assembler - Multi-asset editing with professional transitions.
Creates VIRAL-QUALITY videos with retention-grabbing hooks and dynamic pacing.
Optimized for YouTube Shorts algorithm with first-3-second hook effects.
"""
import os
import random
import time
import math
import numpy as np
from pathlib import Path
from datetime import datetime
from typing import List, Tuple, Optional
from dataclasses import dataclass
from PIL import Image, ImageFilter, ImageDraw, ImageFont, ImageEnhance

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
    # OPTIMIZED HOOK v6.1 (Scroll-stopping but professional)
    # ═══════════════════════════════════════════════════════════════════════════
    'hook_duration': 0.4,              # 0.4s punchy hook
    'hook_zoom_start': 1.15,           # 15% zoom - noticeable punch-in
    'hook_zoom_end': 1.02,             # Slight residual zoom for energy
    'hook_brightness_flash': 1.25,     # 25% brightness pop - visible but not harsh
    'hook_flash_duration': 0.1,        # 100ms flash
    
    # Shake ENABLED - subtle but critical for scroll-stopping
    'hook_shake_enabled': True,
    'hook_shake_duration': 0.3,
    'hook_shake_intensity': 8,         # Subtle shake (not jarring)
    
    # RGB glitch DISABLED - hurts quality perception
    'hook_rgb_glitch_enabled': False,
    'hook_rgb_glitch_time': 0.0,
    'hook_rgb_glitch_duration': 0.0,
    
    # Color inversion disabled
    'hook_invert_enabled': False,
    'hook_invert_duration': 0.0,
    
    # Hook text overlay - KEEP for engagement
    'hook_text_enabled': True,
    'hook_text_duration': 1.5,         # Readable duration
    
    # ═══════════════════════════════════════════════════════════════════════════
    # OPTIMIZED RETENTION v6.1 (Active engagement without being jarring)
    # ═══════════════════════════════════════════════════════════════════════════
    'pattern_interrupt_enabled': True,
    'pattern_interrupt_base_times': [2.5, 5.5, 9.0],   # More frequent recapture
    'pattern_interrupt_randomize': True,
    'pattern_interrupt_randomize_range': 0.5,          # Some variation
    'pattern_interrupt_type': 'zoom_pulse',            # Visible effect
    'pattern_interrupt_duration': 0.12,                # Quick but noticeable
    
    # Micro-zooms - active engagement
    'micro_zoom_enabled': True,
    'micro_zoom_interval': 1.0,        # Every 1s for energy
    'micro_zoom_amount': 1.02,         # 2% pulse - visible but smooth
    
    # Reveal effect - SUBTLE for climax
    'reveal_flash_enabled': True,
    'reveal_flash_intensity': 1.2,     # 20% flash (was 40% - too harsh)
    'reveal_flash_offset': 0.8,        # 0.8s before end
    'reveal_glitch_enabled': False,    # DISABLED - hurts professional look
    'reveal_glitch_duration': 0.0,
    
    # Audio sync
    'audio_sync_enabled': False,
    
    # ═══════════════════════════════════════════════════════════════════════════
    # OPTIMIZED PACING v6.1 (Fast enough to retain, not so fast it's jarring)
    # ═══════════════════════════════════════════════════════════════════════════
    'min_clip_duration': 0.6,          # 0.6s minimum - keeps energy high
    'max_clip_duration': 1.5,          # 1.5s maximum - don't let clips drag
    'first_half_pace': 0.8,            # 0.8s average in first half - hook fast
    'second_half_pace': 1.2,           # 1.2s for climax - can breathe slightly
    'hook_segment_pace': 0.6,          # 0.6s hook cuts - rapid energy
    
    # Escalation - visible tension build
    'escalation_enabled': True,
    'escalation_factor': 0.92,         # 8% faster each cut - noticeable acceleration
    
    # Forced visual changes - active
    'forced_change_interval': 2.0,     # Every 2s - keep viewers engaged
    'forced_change_types': ['zoom_pulse', 'subtle_zoom'],  # Mix of effects
    
    # Ken Burns effect - KEEP but gentler
    'zoom_drift_enabled': True,
    'zoom_drift_amount': 0.05,         # 5% zoom (was 8%)
    'zoom_drift_random': True,
    
    # Tension pulses - visible for impact
    'tension_pulse_enabled': True,
    'tension_pulse_amount': 1.08,      # 8% zoom - visible tension rise
    'tension_pulse_duration': 0.12,    # Quick punch
    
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
    
    def _analyze_emotional_arc(self, script_text: str) -> List[dict]:
        """Analyze script for emotional beats."""
        # Simple keyword-based analysis
        tension_words = ['realized', 'saw', 'heard', 'noticed', 'felt', 'knew']
        climax_words = ['then', 'suddenly', 'but', 'wasn\'t', 'never', 'always']
        
        sentences = script_text.split('.')
        beats = []
        
        for i, sentence in enumerate(sentences):
            sentence_lower = sentence.lower()
            intensity = 2  # Base intensity
            
            for word in tension_words:
                if word in sentence_lower:
                    intensity += 1
                    
            for word in climax_words:
                if word in sentence_lower:
                    intensity += 1
            
            # Later sentences are typically more intense
            position_boost = i / max(len(sentences), 1)
            intensity += int(position_boost * 2)
            
            beats.append({
                'text': sentence.strip(),
                'intensity': min(intensity, 5)
            })
        
        return beats


def create_film_grain(size: tuple, intensity: int = 12) -> np.ndarray:
    """Create realistic film grain pattern."""
    noise = np.random.normal(0, intensity, (*size[::-1], 3))
    return noise.astype(np.int16)


def apply_vignette(frame: np.ndarray, strength: float = 0.35) -> np.ndarray:
    """Apply smooth Gaussian vignette."""
    rows, cols = frame.shape[:2]
    X = np.arange(0, cols)
    Y = np.arange(0, rows)
    X, Y = np.meshgrid(X, Y)
    center_x, center_y = cols / 2, rows / 2
    sigma = max(rows, cols) * 0.5
    mask = np.exp(-((X - center_x)**2 + (Y - center_y)**2) / (2 * sigma**2))
    mask = 1 - (1 - mask) * strength
    mask = np.dstack([mask] * 3)
    result = frame * mask
    return result.astype(np.uint8)


def apply_cinematic_grade(frame: np.ndarray) -> np.ndarray:
    """Apply a strong but clean high-contrast cinematic grade."""
    result = frame.astype(np.float32)
    
    # Lift blacks slightly
    result = np.clip(result + 8, 0, 255)
    
    # Increase contrast
    mid = 128
    result = np.clip((result - mid) * 1.08 + mid, 0, 255)
    
    # Teal-orange color grade
    luminance = np.mean(result, axis=2, keepdims=True)
    shadow_mask = np.clip(1 - (luminance / 128), 0, 1)
    highlight_mask = np.clip((luminance - 128) / 127, 0, 1)
    
    # Shadows: add teal
    result[:, :, 0] = np.clip(result[:, :, 0] - shadow_mask[:, :, 0] * 6, 0, 255)
    result[:, :, 2] = np.clip(result[:, :, 2] + shadow_mask[:, :, 0] * 8, 0, 255)
    
    # Highlights: add warmth
    result[:, :, 0] = np.clip(result[:, :, 0] + highlight_mask[:, :, 0] * 6, 0, 255)
    
    return result.astype(np.uint8)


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
                    is_first_clip: bool = False) -> np.ndarray:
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
    result = frame.copy()
    hook_duration = VIRAL_CONFIG['hook_duration']  # Now 0.8s
    
    # ═══════════════════════════════════════════════════════════════════════════
    # FIRST-FRAME BRIGHTNESS FLASH (scroll-stopper)
    # ═══════════════════════════════════════════════════════════════════════════
    if t < VIRAL_CONFIG['hook_flash_duration'] and is_first_clip:
        flash_progress = t / VIRAL_CONFIG['hook_flash_duration']
        brightness = VIRAL_CONFIG['hook_brightness_flash'] * (1 - flash_progress) + flash_progress
        result = np.clip(result * brightness, 0, 255).astype(np.uint8)
    
    # ═══════════════════════════════════════════════════════════════════════════
    # RGB GLITCH BURST (attention-grabbing)
    # ═══════════════════════════════════════════════════════════════════════════
    if is_first_clip and VIRAL_CONFIG['hook_rgb_glitch_enabled']:
        glitch_start = VIRAL_CONFIG['hook_rgb_glitch_time']
        glitch_end = glitch_start + VIRAL_CONFIG['hook_rgb_glitch_duration']
        if glitch_start <= t < glitch_end:
            # Intense RGB glitch for the burst
            result = apply_aggressive_rgb_glitch(result)
    
    # ═══════════════════════════════════════════════════════════════════════════
    # SHAKE EFFECT (adds energy and motion)
    # ═══════════════════════════════════════════════════════════════════════════
    if is_first_clip and VIRAL_CONFIG['hook_shake_enabled'] and t < VIRAL_CONFIG['hook_shake_duration']:
        shake_progress = t / VIRAL_CONFIG['hook_shake_duration']
        intensity = VIRAL_CONFIG['hook_shake_intensity'] * (1 - shake_progress)  # Decay shake
        result = apply_shake_effect(result, t, intensity)
    
    # ═══════════════════════════════════════════════════════════════════════════
    # AGGRESSIVE ZOOM (120% → 102%)
    # ═══════════════════════════════════════════════════════════════════════════
    if is_first_clip and t <= hook_duration:
        progress = t / hook_duration
        # Ease-out cubic for smooth but fast deceleration
        eased_progress = 1 - (1 - progress) ** 3
        
        zoom_start = VIRAL_CONFIG['hook_zoom_start']  # 1.20
        zoom_end = VIRAL_CONFIG['hook_zoom_end']      # 1.02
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
    
    interrupt_duration = VIRAL_CONFIG['pattern_interrupt_duration']
    interrupt_type = VIRAL_CONFIG['pattern_interrupt_type']
    
    for interrupt_time in interrupt_times:
        if interrupt_time > total_duration:
            continue
        if interrupt_time <= t < interrupt_time + interrupt_duration:
            if interrupt_type == 'rgb_glitch':
                return apply_aggressive_rgb_glitch(frame)
            elif interrupt_type == 'flash':
                brightness = 1.25
                return np.clip(frame * brightness, 0, 255).astype(np.uint8)
            elif interrupt_type == 'zoom_pulse':
                return apply_zoom_to_frame(frame, VIRAL_CONFIG['tension_pulse_amount'])
            elif interrupt_type == 'subtle_zoom':
                # v6.0: Gentler zoom that doesn't jar viewers
                return apply_zoom_to_frame(frame, 1.02)  # Only 2% zoom
    
    return frame


def apply_reveal_flash(frame: np.ndarray, t: float, total_duration: float) -> np.ndarray:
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
    if not VIRAL_CONFIG['reveal_flash_enabled']:
        return frame
    
    reveal_time = total_duration - VIRAL_CONFIG['reveal_flash_offset']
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
    progress = t / max(clip_duration, 0.1)
    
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


def calculate_viral_pacing(total_duration: float, num_clips: int) -> List[float]:
    """
    Calculate clip durations with viral pacing - faster cuts in first half,
    slightly longer for emotional climax in second half.
    
    Args:
        total_duration: Total video duration
        num_clips: Number of clips to distribute
    
    Returns:
        List of durations for each clip
    """
    if num_clips <= 1:
        return [total_duration]
    
    first_half_pace = VIRAL_CONFIG['first_half_pace']
    second_half_pace = VIRAL_CONFIG['second_half_pace']
    min_dur = VIRAL_CONFIG['min_clip_duration']
    max_dur = VIRAL_CONFIG['max_clip_duration']
    
    durations = []
    midpoint = num_clips // 2
    
    for i in range(num_clips):
        if i < midpoint:
            # First half: faster cuts with some randomness
            base_dur = first_half_pace
            dur = base_dur + random.uniform(-0.3, 0.3)
        else:
            # Second half: slightly longer for climax buildup
            base_dur = second_half_pace
            dur = base_dur + random.uniform(-0.4, 0.4)
        
        dur = max(min_dur, min(max_dur, dur))
        durations.append(dur)
    
    # Normalize to match total duration
    total_planned = sum(durations)
    scale = total_duration / total_planned
    durations = [d * scale for d in durations]
    
    # Ensure minimum duration constraints
    durations = [max(min_dur, d) for d in durations]
    
    return durations


def create_hook_text_overlay(story_output, archetype_name: str, size: tuple) -> Optional[np.ndarray]:
    """
    Create a scroll-stopping hook card based on the generated story.
    """
    category = getattr(story_output, "content_category", "mystery")
    hook_line = getattr(story_output, "hook_line", "").strip()

    category_hooks = {
        "mystery": "WATCH THIS TWICE",
        "reddit_story": "THIS ESCALATES FAST",
        "psychology": "NOBODY TALKS ABOUT THIS",
        "shock": "WAIT FOR THE REVEAL",
        "controversy": "PEOPLE ARGUE ABOUT THIS",
        "social_commentary": "THIS FEELS TOO REAL",
        "motivation": "READ THIS AGAIN",
        "unbelievable": "THIS SOUNDS FAKE",
        "conspiracy": "TELL ME THIS IS RANDOM",
        "creepy_story": "THIS SHOULD NOT HAPPEN",
    }

    if hook_line:
        text = " ".join(hook_line.upper().split()[:5]).strip(" .!?")
    else:
        text = category_hooks.get(category, archetype_name.upper())

    if len(text) < 8:
        text = category_hooks.get(category, archetype_name.upper())
    
    width, height = size
    img = Image.new('RGBA', (width, 200), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    # Try larger, impactful fonts
    font_size = 48
    font = None
    for font_name in ['Impact.ttf', 'Inter-Bold.ttf', 'arialbd.ttf', 'arial.ttf']:
        try:
            font = ImageFont.truetype(font_name, font_size)
            break
        except:
            continue
    if font is None:
        font = ImageFont.load_default()
    
    # Center the text
    if hasattr(draw, 'textbbox'):
        bbox = draw.textbbox((0, 0), text, font=font)
        text_w = bbox[2] - bbox[0]
    else:
        text_w, _ = draw.textsize(text, font=font)
    
    x = (width - text_w) // 2
    y = 80
    
    # Strong glow/shadow effect
    glow_color = (0, 0, 0, 180)
    for offset in range(6, 0, -2):
        for ox in range(-offset, offset + 1, 2):
            for oy in range(-offset, offset + 1, 2):
                draw.text((x + ox, y + oy), text, font=font, fill=glow_color)
    
    # Main text in bright yellow/white
    draw.text((x, y), text, font=font, fill=(255, 231, 122, 255))
    
    return np.array(img)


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
    _OVERLAY_CACHE[cache_key] = result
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
        _OVERLAY_CACHE[cache_key] = result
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
    _OVERLAY_CACHE[cache_key] = result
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
    _OVERLAY_CACHE[cache_key] = result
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


def blend_rgba_overlay(frame: np.ndarray, overlay: np.ndarray) -> np.ndarray:
    """
    Blend an RGBA overlay onto an RGB frame.
    
    Args:
        frame: RGB frame (H, W, 3)
        overlay: RGBA overlay (H, W, 4)
        
    Returns:
        Blended RGB frame
    """
    if overlay.ndim != 3 or overlay.shape[2] != 4:
        return frame

    frame_h, frame_w = frame.shape[:2]
    overlay_h, overlay_w = overlay.shape[:2]

    if overlay_h != frame_h or overlay_w != frame_w:
        canvas = np.zeros((frame_h, frame_w, 4), dtype=overlay.dtype)
        copy_h = min(frame_h, overlay_h)
        copy_w = min(frame_w, overlay_w)
        offset_y = max(0, (frame_h - copy_h) // 2)
        offset_x = max(0, (frame_w - copy_w) // 2)
        src_y = max(0, (overlay_h - copy_h) // 2)
        src_x = max(0, (overlay_w - copy_w) // 2)
        canvas[offset_y:offset_y + copy_h, offset_x:offset_x + copy_w] = overlay[src_y:src_y + copy_h, src_x:src_x + copy_w]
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
) -> "ImageClip":
    """Render a short caption chunk with one active word highlighted."""
    from moviepy.editor import ImageClip

    cache_key = (text, active_word_index, duration, size, fontsize)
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
    for fname in ["Impact.ttf", "Inter-Bold.ttf", "Roboto-Black.ttf", "arialbd.ttf", "arial.ttf"]:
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
            fill = active_color if global_index == active_word_index else inactive_color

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
    _SUBTITLE_CACHE[cache_key] = array
    return ImageClip(array).set_duration(float(duration)).set_fps(60)


def build_kinetic_subtitle_clips(story_output, target_width: int, target_height: int) -> List["ImageClip"]:
    """Build word-by-word highlight captions from sentence timing data."""
    subtitle_y_position = int(target_height * 0.67)
    subtitle_clips = []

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
                word_duration = max(0.1, chunk_duration * (weight / max(chunk_weight_total, 1)))
                txt_clip = create_kinetic_subtitle_clip(
                    chunk_text,
                    active_idx,
                    duration=word_duration,
                    size=(target_width, 320),
                )
                txt_clip = txt_clip.set_position(("center", subtitle_y_position))
                txt_clip = txt_clip.set_start(word_cursor)
                subtitle_clips.append(txt_clip)
                word_cursor += word_duration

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
    archetype_name: str = "Unknown"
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
        VideoFileClip, AudioFileClip, CompositeVideoClip,
        concatenate_videoclips, ImageClip
    )
    from core.config import PipelineConfig
    
    start_time = time.time()
    total_steps = 6
    
    def print_progress(step: str, current: int):
        elapsed = time.time() - start_time
        print(f"      [{current}/{total_steps}] {step} | Elapsed: {elapsed:.1f}s", flush=True)
    
    print_progress("Loading audio", 1)
    
    # Get target duration from audio
    duration = story_output.duration_seconds
    if audio_path and os.path.exists(audio_path):
        try:
            audio_clip = AudioFileClip(audio_path)
            duration = audio_clip.duration
        except Exception as e:
            print(f"      Warning: Could not load audio: {e}")
            audio_clip = None
    else:
        audio_clip = None
    
    print_progress("Processing clips with VIRAL pacing", 2)
    
    # Target dimensions
    target_width, target_height = 1080, 1920
    target_fps = PipelineConfig.get_video_preset().fps
    
    # Calculate viral pacing - faster cuts in first half
    segment_durations = calculate_viral_pacing(duration, len(clips))
    print(f"      Viral pacing: {[f'{d:.1f}s' for d in segment_durations]}")
    
    processed_clips = []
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
    
    print_progress("Applying VIRAL effects (hook zoom + drift)", 4)
    
    # Determine zoom drift direction for variety
    zoom_in_direction = random.choice([True, False])
    clip_duration = duration
    hook_overlay = create_hook_text_overlay(story_output, archetype_name, (target_width, target_height))
    interrupt_times = []
    if VIRAL_CONFIG.get("pattern_interrupt_enabled"):
        for base_time in VIRAL_CONFIG["pattern_interrupt_base_times"]:
            if VIRAL_CONFIG.get("pattern_interrupt_randomize", False):
                randomized = max(0.6, base_time + random.uniform(-VIRAL_CONFIG.get("pattern_interrupt_randomize_range", 0.5), VIRAL_CONFIG.get("pattern_interrupt_randomize_range", 0.5)))
                interrupt_times.append(randomized)
            else:
                interrupt_times.append(base_time)
    
    # Apply time-aware cinematic effects with FULL RETENTION OPTIMIZATION
    def add_viral_effects(get_frame, t):
        """
        Time-aware effects for MAXIMUM RETENTION:
        - Hook effects (first 0.8s): zoom + flash + shake + RGB glitch
        - Pattern interrupts (3s, 7s, 12s): RGB glitch bursts
        - Reveal flash (1.5s before end): brightness boost
        - Continuous: zoom drift + cinematic grading + grain + vignette
        """
        frame = get_frame(t)
        
        # ═══════════════════════════════════════════════════════════════════════
        # FIRST-SECOND HOOK (shake + flash + glitch + zoom)
        # ═══════════════════════════════════════════════════════════════════════
        frame = apply_hook_zoom(frame, t, clip_duration, is_first_clip=True)
        
        # ═══════════════════════════════════════════════════════════════════════
        # PATTERN INTERRUPTS (recapture attention at 3s, 7s, 12s)
        # ═══════════════════════════════════════════════════════════════════════
        frame = apply_pattern_interrupt(frame, t, clip_duration, interrupt_times_cache=interrupt_times)
        
        # ═══════════════════════════════════════════════════════════════════════
        # REVEAL FLASH (heighten twist impact 1.5s before end)
        # ═══════════════════════════════════════════════════════════════════════
        frame = apply_reveal_flash(frame, t, clip_duration)
        
        # ═══════════════════════════════════════════════════════════════════════
        # CONTINUOUS EFFECTS (always active)
        # ═══════════════════════════════════════════════════════════════════════
        # Apply continuous zoom drift (Ken Burns effect)
        frame = apply_zoom_drift(frame, t, clip_duration, zoom_in=zoom_in_direction)
        
        # Apply cinematic color grading and final mobile-viewing polish.
        result = apply_cinematic_grade(frame)
        result = apply_final_polish(result)
        
        # Add film grain for texture
        grain = create_film_grain((frame.shape[1], frame.shape[0]), intensity=10)
        result = np.clip(result.astype(np.int16) + grain, 0, 255).astype(np.uint8)
        
        # Apply vignette
        result = apply_vignette(result, strength=0.3)
        
        # ═══════════════════════════════════════════════════════════════════════
        # OUTLIER EFFECTS (Hidden details for rewatchability)
        # ═══════════════════════════════════════════════════════════════════════
        # 1. Hidden Shadow Entities
        if VIRAL_CONFIG['hidden_shadow_enabled']:
            result = apply_hidden_shadow(result, t, clip_duration)
            
        # 2. Subliminal Flashes (Scary frames)
        if VIRAL_CONFIG['subliminal_flash_enabled']:
            result = apply_subliminal_flash(result, t, clip_duration)
            
        # 3. Hidden Text ("Behind you")
        if VIRAL_CONFIG['hidden_text_enabled']:
            result = apply_hidden_text(result, t, clip_duration)
        
        # ═══════════════════════════════════════════════════════════════════════
        # ENGAGEMENT CTAs (Subscribe/Like/Follow at strategic times)
        # ═══════════════════════════════════════════════════════════════════════
        result = apply_engagement_overlay(result, t, clip_duration, 
                                          (target_width, target_height))

        if hook_overlay is not None and t <= VIRAL_CONFIG.get("hook_text_duration", 1.5):
            result = blend_rgba_overlay(result, hook_overlay)
        
        # ═══════════════════════════════════════════════════════════════════════
        # CHANNEL WATERMARK (appears after first 3 seconds)
        # ═══════════════════════════════════════════════════════════════════════
        if t > 3.0:
            watermark = create_watermark_overlay((target_width, target_height))
            result = blend_rgba_overlay(result, watermark)
            
        return result
    
    base_clip = base_clip.fl(add_viral_effects)
    
    # Ensure clip properties
    base_clip.duration = float(duration)
    base_clip.fps = float(target_fps)
    
    print_progress("Adding subtitles", 5)
    
    subtitle_clips = build_kinetic_subtitle_clips(story_output, target_width, target_height)
    
    # Composite with explicit size
    final = CompositeVideoClip([base_clip] + subtitle_clips, size=(target_width, target_height))
    final.duration = float(duration)
    final.fps = float(target_fps)
    
    # Add audio
    if audio_clip:
        final = final.set_audio(audio_clip)
    else:
        final = final.without_audio()
    
    print_progress("Encoding video", 6)
    
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    
    # Write to temp then re-encode with ULTRA QUALITY settings
    temp_output = str(Path(output_path).with_suffix('.temp.mp4'))
    
    final.write_videofile(
        temp_output,
        fps=target_fps,
        codec='libx264',
        preset='veryslow',
        audio_codec='aac',
        audio_bitrate='320k',
        bitrate='30000k',
        logger=None,
    )
    
    # Re-encode for compatibility with ULTRA QUALITY
    import subprocess
    
    ffmpeg_cmd = [
        'ffmpeg', '-y',
        '-i', temp_output,
        '-c:v', 'libx264',
        '-profile:v', 'high',  # High profile for better quality
        '-level', '5.1',  # Higher level for HD+
        '-pix_fmt', 'yuv420p',
        '-crf', '10',  # Near-lossless quality (was 15)
        '-preset', 'veryslow',
        '-b:v', '30M',
        '-maxrate', '36M',
        '-bufsize', '48M',
        '-r', str(target_fps),
        '-c:a', 'aac',
        '-b:a', '320k',  # CD-quality audio
        '-movflags', '+faststart',
        output_path
    ]
    
    try:
        result = subprocess.run(ffmpeg_cmd, capture_output=True, text=True, timeout=300)
        if result.returncode == 0:
            os.remove(temp_output)
            print("      Re-encoding complete")
        else:
            os.rename(temp_output, output_path)
    except Exception as e:
        if os.path.exists(temp_output):
            os.rename(temp_output, output_path)
    
    # Cleanup
    for clip in processed_clips:
        clip.close()
    base_clip.close()
    if audio_clip:
        audio_clip.close()
    
    elapsed_total = time.time() - start_time
    print(f"      Completed in {elapsed_total:.1f}s")
    
    return output_path



# ═══════════════════════════════════════════════════════════════════════════════
# OUTLIER EFFECT FUNCTIONS
# ═══════════════════════════════════════════════════════════════════════════════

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
        assets_dir = Path(r"H:\Personal\Yt videos\Yt_content_gen\assets\visuals")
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


if __name__ == "__main__":
    print("Advanced Visual Assembler loaded successfully")
    print("Use assemble_advanced_video() for multi-clip editing")

