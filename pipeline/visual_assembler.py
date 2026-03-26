import os
import time
import numpy as np
from PIL import Image
from pipeline.story_generator import StoryOutput

if not hasattr(Image, 'ANTIALIAS'):
    Image.ANTIALIAS = Image.LANCZOS


def create_film_grain(size: tuple, intensity: int = 12) -> np.ndarray:
    """Create realistic film grain pattern (not random noise)."""
    # Use Gaussian noise for more natural film grain
    noise = np.random.normal(0, intensity, (*size[::-1], 3))
    return noise.astype(np.int16)


def apply_vignette(frame: np.ndarray, strength: float = 0.35) -> np.ndarray:
    """Apply smooth Gaussian vignette with soft edges."""
    rows, cols = frame.shape[:2]
    X = np.arange(0, cols)
    Y = np.arange(0, rows)
    X, Y = np.meshgrid(X, Y)
    center_x, center_y = cols / 2, rows / 2
    # Use Gaussian falloff for smoother vignette
    sigma = max(rows, cols) * 0.5
    mask = np.exp(-((X - center_x)**2 + (Y - center_y)**2) / (2 * sigma**2))
    mask = 1 - (1 - mask) * strength
    mask = np.dstack([mask] * 3)
    result = frame * mask
    return result.astype(np.uint8)


def apply_cinematic_grade(frame: np.ndarray) -> np.ndarray:
    """Apply professional cinematic color grading (teal shadows, orange highlights)."""
    result = frame.astype(np.float32)
    
    # Lift blacks slightly (avoid crushed blacks) - add 8 to shadows
    result = np.clip(result + 8, 0, 255)
    
    # Increase contrast slightly
    mid = 128
    result = np.clip((result - mid) * 1.08 + mid, 0, 255)
    
    # Teal-orange color grade (subtle)
    # Add teal to shadows (boost blue, reduce red in dark areas)
    luminance = np.mean(result, axis=2, keepdims=True)
    shadow_mask = np.clip(1 - (luminance / 128), 0, 1)
    highlight_mask = np.clip((luminance - 128) / 127, 0, 1)
    
    # Shadows: add teal (reduce red, boost blue slightly)
    result[:, :, 0] = np.clip(result[:, :, 0] - shadow_mask[:, :, 0] * 6, 0, 255)  # Red
    result[:, :, 2] = np.clip(result[:, :, 2] + shadow_mask[:, :, 0] * 8, 0, 255)  # Blue
    
    # Highlights: add warmth (boost red slightly)
    result[:, :, 0] = np.clip(result[:, :, 0] + highlight_mask[:, :, 0] * 6, 0, 255)  # Red
    
    return result.astype(np.uint8)


def print_progress(start_time: float, step: str, total_steps: int, current_step: int):
    elapsed = time.time() - start_time
    avg_per_step = elapsed / max(current_step, 1)
    remaining = avg_per_step * (total_steps - current_step)
    print(f"      [{current_step}/{total_steps}] {step} | Elapsed: {elapsed:.1f}s | Est. remaining: {remaining:.1f}s", flush=True)


def assemble_video(story_output: StoryOutput, visual_path: str, output_path: str, audio_path: str = None) -> str:
    # Lazy import to avoid WinError 6 on Windows
    from moviepy.editor import VideoFileClip, CompositeVideoClip, concatenate_videoclips
    from core.config import PipelineConfig
    from pipeline.advanced_visual_assembler import build_kinetic_subtitle_clips

    if not os.path.exists(visual_path):
        raise FileNotFoundError(f"Visual asset not found: {visual_path}")
    
    start_time = time.time()
    duration = story_output.duration_seconds
    target_fps = PipelineConfig.get_video_preset().fps
    total_steps = 6
    
    print_progress(start_time, "Loading video", total_steps, 1)
    base_clip = VideoFileClip(visual_path)
    
    # If audio is provided, use its duration
    if audio_path and os.path.exists(audio_path):
        try:
            from moviepy.audio.io.AudioFileClip import AudioFileClip
            audio_clip = AudioFileClip(audio_path)
            duration = audio_clip.duration
            print(f"      Using audio duration: {duration:.1f}s")
        except Exception as e:
            print(f"      Warning: Failed to load audio duration: {e}")
    
    # Loop video if it's shorter than audio duration
    if base_clip.duration < duration:
        print(f"      Looping video: {base_clip.duration:.1f}s -> {duration:.1f}s")
        # Calculate how many times we need to loop
        n_loops = int(duration / base_clip.duration) + 1
        # Create looped clip
        clips = [base_clip] * n_loops
        base_clip = concatenate_videoclips(clips, method="compose")
        base_clip = base_clip.subclip(0, duration)
    else:
        # Trim to match audio duration
        base_clip = base_clip.subclip(0, min(base_clip.duration, duration))
    
    print_progress(start_time, "Converting to 9:16 portrait", total_steps, 2)
    # Target: 1080x1920 (9:16 aspect ratio for YouTube Shorts)
    target_width = 1080
    target_height = 1920
    target_aspect = target_width / target_height  # 0.5625
    
    # Get source dimensions
    src_width, src_height = base_clip.size
    src_aspect = src_width / src_height
    
    if src_aspect > target_aspect:
        # Source is wider - crop sides (or fit to height and crop width)
        new_height = target_height
        new_width = int(new_height * src_aspect)
        base_clip = base_clip.resize(height=new_height)
        # Center crop to target width
        x_center = new_width // 2
        x1 = x_center - (target_width // 2)
        x2 = x_center + (target_width // 2)
        base_clip = base_clip.crop(x1=x1, x2=x2)
    else:
        # Source is taller or equal - fit to width and crop height or letterbox
        new_width = target_width
        new_height = int(new_width / src_aspect)
        base_clip = base_clip.resize(width=new_width)
        if new_height >= target_height:
            # Crop to target height (center crop)
            y_center = new_height // 2
            y1 = y_center - (target_height // 2)
            y2 = y_center + (target_height // 2)
            base_clip = base_clip.crop(y1=y1, y2=y2)
        else:
            # Add black bars (letterbox) - rare case
            from moviepy.video.fx.all import margin
            top_margin = (target_height - new_height) // 2
            base_clip = margin(base_clip, top=top_margin, bottom=top_margin, color=(0, 0, 0))
    
    print(f"      Output size: {target_width}x{target_height} (9:16)")
    
    print_progress(start_time, "Applying zoom", total_steps, 3)
    def zoom_effect(t):
        return 1 + 0.003 * t  # Subtle zoom
    base_clip = base_clip.resize(zoom_effect)
    
    print_progress(start_time, "Applying cinematic effects", total_steps, 4)
    def add_effects(frame):
        # Apply cinematic color grading
        result = apply_cinematic_grade(frame)
        # Add film grain
        grain = create_film_grain((frame.shape[1], frame.shape[0]), intensity=10)
        result = np.clip(result.astype(np.int16) + grain, 0, 255).astype(np.uint8)
        # Apply smooth vignette
        result = apply_vignette(result, strength=0.3)
        return result
    base_clip = base_clip.fl_image(add_effects)
    
    # Explicitly set duration and fps on base clip
    base_clip.duration = float(duration)
    base_clip.fps = float(target_fps)
    
    print_progress(start_time, "Creating subtitles", total_steps, 5)
    subtitle_clips = build_kinetic_subtitle_clips(story_output, target_width, target_height)
    
    print(f"      Base clip: {type(base_clip)} Duration: {base_clip.duration} FPS: {base_clip.fps}")
    
    final = CompositeVideoClip([base_clip] + subtitle_clips)
    final.duration = float(duration)
    final.fps = float(target_fps)
    
    if audio_path and os.path.exists(audio_path):
        try:
            final = final.set_audio(audio_clip)
        except Exception:
            pass # audio_clip might not be defined if import failed
    else:
        final = final.without_audio()
    
    from pathlib import Path
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    
    print_progress(start_time, "Encoding video", total_steps, 6)
    print(f"      Writing to: {Path(output_path).name}", flush=True)
    
    # Write to temp file first
    temp_output = str(Path(output_path).with_suffix('.temp.mp4'))
    
    final.write_videofile(
        temp_output,
        fps=target_fps,
        codec='libx264',
        preset='veryslow',
        audio_codec='aac',
        audio_bitrate='320k',
        bitrate='30000k',
        logger='bar',
    )
    
    # Re-encode with ffmpeg to ensure yuv420p and proper compatibility
    print("      Re-encoding for compatibility...", flush=True)
    import subprocess
    
    ffmpeg_cmd = [
        'ffmpeg', '-y',
        '-i', temp_output,
        '-c:v', 'libx264',
        '-profile:v', 'baseline',  # Maximum compatibility
        '-level', '5.1',
        '-pix_fmt', 'yuv420p',     # Required for browser playback
        '-crf', '10',
        '-preset', 'veryslow',
        '-r', str(target_fps),
        '-c:a', 'aac',
        '-b:a', '320k',
        '-movflags', '+faststart', # Enable progressive download
        output_path
    ]
    
    try:
        result = subprocess.run(ffmpeg_cmd, capture_output=True, text=True, timeout=300)
        if result.returncode == 0:
            # Remove temp file
            try:
                os.remove(temp_output)
            except:
                pass
            print("      Re-encoding complete", flush=True)
        else:
            print(f"      Warning: Re-encoding failed, using original")
            print(f"      FFmpeg error: {result.stderr[:200]}")
            # Use original temp file
            if os.path.exists(temp_output):
                os.rename(temp_output, output_path)
    except Exception as e:
        print(f"      Warning: FFmpeg not available ({e}), using original encoding")
        if os.path.exists(temp_output):
            os.rename(temp_output, output_path)
    
    elapsed_total = time.time() - start_time
    print(f"      Completed in {elapsed_total:.1f}s", flush=True)
    
    base_clip.close()
    if audio_path and os.path.exists(audio_path):
        try:
            audio_clip.close()
        except:
            pass
    
    return output_path
