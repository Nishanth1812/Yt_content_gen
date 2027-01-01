import os
import time
import numpy as np
from PIL import Image
from pipeline.effects import create_film_grain, apply_vignette, apply_cinematic_grade
from pipeline.story_generator import StoryOutput
from core.subprocess_runner import SubprocessTimeout

if not hasattr(Image, 'ANTIALIAS'):
    Image.ANTIALIAS = Image.LANCZOS


def print_progress(start_time: float, step: str, total_steps: int, current_step: int):
    elapsed = time.time() - start_time
    avg_per_step = elapsed / max(current_step, 1)
    remaining = avg_per_step * (total_steps - current_step)
    print(f"      [{current_step}/{total_steps}] {step} | Elapsed: {elapsed:.1f}s | Est. remaining: {remaining:.1f}s", flush=True)


def assemble_video(
    story_output: StoryOutput,
    visual_path: str,
    output_path: str,
    audio_path: str = None,
    target_resolution: tuple[int, int] | None = None,
    target_fps: int | None = None,
) -> str:
    # Lazy import to avoid WinError 6 on Windows
    from moviepy.editor import VideoFileClip, CompositeVideoClip, concatenate_videoclips
    from core.config import PipelineConfig
    from pipeline.advanced_visual_assembler import (
        TerminalEncodingLogger,
        attach_requested_audio,
        build_kinetic_subtitle_clips,
        close_moviepy_clips,
        load_requested_audio,
        run_ffmpeg_with_progress,
    )

    if not os.path.exists(visual_path):
        raise FileNotFoundError(f"Visual asset not found: {visual_path}")
    
    start_time = time.time()
    duration = story_output.duration_seconds
    target_fps = int(
        target_fps
        or getattr(PipelineConfig, "target_fps", PipelineConfig.get_video_preset().fps)
    )
    total_steps = 6
    
    base_clip = None
    audio_clip = None
    subtitle_clips = []
    final = None

    try:
        print_progress(start_time, "Loading video", total_steps, 1)
        base_clip = VideoFileClip(visual_path)
    
        # Requested narration audio must load; a failure aborts the render.
        audio_clip = None
        if audio_path:
            audio_clip = load_requested_audio(audio_path)
            duration = audio_clip.duration
            print(f"      Using audio duration: {duration:.1f}s")
    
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
        target_width, target_height = tuple(
            target_resolution
            or getattr(PipelineConfig, "target_resolution", (1080, 1920))
        )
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
    
        final = attach_requested_audio(final, audio_clip)
    
        from pathlib import Path
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    
        print_progress(start_time, "Encoding video", total_steps, 6)
        print(f"      Writing to: {Path(output_path).name}", flush=True)
        print("      Encode: MoviePy render starting (single pass, final quality)...", flush=True)
    
        # Write directly with the final quality settings — yuv420p and faststart
        # baked into the first (and only) encode pass.
        temp_output = str(Path(output_path).with_suffix('.temp.mp4'))
    
        final.write_videofile(
            temp_output,
            fps=target_fps,
            codec='libx264',
            preset='slow',
            audio_codec='aac',
            audio_bitrate='320k',
            ffmpeg_params=[
                '-profile:v', 'baseline',  # Maximum compatibility
                '-level', '5.1',
                '-pix_fmt', 'yuv420p',     # Required for browser playback
                '-crf', '10',
                '-movflags', '+faststart', # Enable progressive download
            ],
            logger=TerminalEncodingLogger("MoviePy render").impl,
        )
        print("      Encode complete", flush=True)
    
        # Stream-copy remux only (no re-encode) to guarantee faststart moov placement.
        print("      Remux pass: FFmpeg stream-copy (faststart)...", flush=True)
    
        ffmpeg_cmd = [
            'ffmpeg', '-y',
            '-i', temp_output,
            '-c', 'copy',
            '-movflags', '+faststart',
            output_path
        ]
    
        try:
            result_code = run_ffmpeg_with_progress(
                ffmpeg_cmd,
                duration=duration,
                label="FFmpeg remux",
                timeout=600,
            )
            if result_code == 0:
                try:
                    os.remove(temp_output)
                except:
                    pass
                print("      Remux complete", flush=True)
            else:
                print(f"      Warning: Remux failed, using original")
                if os.path.exists(temp_output):
                    os.replace(temp_output, output_path)
        except SubprocessTimeout as e:
            # Deadline hit: the child was killed and reaped. The MoviePy encode is complete,
            # so keep it (only the faststart remux is lost) and say so explicitly.
            print(f"      Warning: FFmpeg remux timed out after 600s ({e.stderr_tail[-200:]}); using original encoding")
            if os.path.exists(temp_output):
                os.replace(temp_output, output_path)
        except Exception as e:
            print(f"      Warning: FFmpeg not available ({e}), using original encoding")
            if os.path.exists(temp_output):
                os.replace(temp_output, output_path)
    
        elapsed_total = time.time() - start_time
        print(f"      Completed in {elapsed_total:.1f}s", flush=True)
        return output_path
    finally:
        close_moviepy_clips(base_clip, audio_clip, final, *subtitle_clips)
