import os
import time
import numpy as np
from PIL import Image, ImageFilter
from pipeline.story_generator import StoryOutput

if not hasattr(Image, 'ANTIALIAS'):
    Image.ANTIALIAS = Image.LANCZOS


def create_grain_frame(size: tuple, intensity: int = 30) -> np.ndarray:
    noise = np.random.randint(0, intensity, (*size[::-1], 3), dtype=np.uint8)
    return noise


def apply_vignette(frame: np.ndarray, strength: float = 0.4) -> np.ndarray:
    rows, cols = frame.shape[:2]
    X = np.arange(0, cols)
    Y = np.arange(0, rows)
    X, Y = np.meshgrid(X, Y)
    center_x, center_y = cols / 2, rows / 2
    mask = np.sqrt((X - center_x) ** 2 + (Y - center_y) ** 2)
    mask = mask / mask.max()
    mask = 1 - mask * strength
    mask = np.dstack([mask] * 3)
    result = frame * mask
    return result.astype(np.uint8)


def print_progress(start_time: float, step: str, total_steps: int, current_step: int):
    elapsed = time.time() - start_time
    avg_per_step = elapsed / max(current_step, 1)
    remaining = avg_per_step * (total_steps - current_step)
    print(f"      [{current_step}/{total_steps}] {step} | Elapsed: {elapsed:.1f}s | Est. remaining: {remaining:.1f}s", flush=True)


def assemble_video(story_output: StoryOutput, visual_path: str, output_path: str, audio_path: str = None) -> str:
    # Lazy import to avoid WinError 6 on Windows
    from moviepy.editor import VideoFileClip, TextClip, CompositeVideoClip, concatenate_videoclips
    
    if not os.path.exists(visual_path):
        raise FileNotFoundError(f"Visual asset not found: {visual_path}")
    
    start_time = time.time()
    duration = story_output.duration_seconds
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
    
    # clip_duration = min(base_clip.duration, duration)
    # # Loop video if it's shorter than audio
    # if base_clip.duration < duration:
    #     # Calculate how many times we need to loop
    #     n_loops = int(duration / base_clip.duration) + 1
    #     base_clip = concatenate_videoclips([base_clip] * n_loops)
    #     base_clip = base_clip.subclip(0, duration)
    # else:
    #     base_clip = base_clip.subclip(0, duration)
    
    print_progress(start_time, "Resizing", total_steps, 2)
    base_clip = base_clip.resize(height=720)
    
    print_progress(start_time, "Applying zoom", total_steps, 3)
    def zoom_effect(t):
        return 1 + 0.004 * t
    base_clip = base_clip.resize(zoom_effect)
    
    print_progress(start_time, "Applying grain + vignette", total_steps, 4)
    def add_effects(frame):
        grain = create_grain_frame((frame.shape[1], frame.shape[0]), intensity=15)
        result = np.clip(frame.astype(np.int16) + grain.astype(np.int16) - 8, 0, 255)
        result = apply_vignette(result.astype(np.uint8), strength=0.4)
        return result
    base_clip = base_clip.fl_image(add_effects)
    
    # Explicitly set duration and fps on base clip
    base_clip.duration = float(duration)
    base_clip.fps = 24.0
    
    from moviepy.editor import ImageClip

    def create_text_clip(text, duration, size, fontsize=30, color='white', font='Arial'):
        # Create image with PIL
        img = Image.new('RGBA', size, (0, 0, 0, 0))
        from PIL import ImageDraw, ImageFont
        draw = ImageDraw.Draw(img)
        
        # Load font (fallback to default if needed)
        try:
            font_obj = ImageFont.truetype("arial.ttf", fontsize)
        except IOError:
            font_obj = ImageFont.load_default()
            
        # Calculate text position (centered)
        if hasattr(draw, 'textbbox'):
            bbox = draw.textbbox((0, 0), text, font=font_obj)
            text_w = bbox[2] - bbox[0]
            text_h = bbox[3] - bbox[1]
        else:
            text_w, text_h = draw.textsize(text, font=font_obj)
            
        x = (size[0] - text_w) // 2
        y = (size[1] - text_h) // 2
        
        # Draw text with outline
        outline_color = 'black'
        stroke_width = 2
        for adj in range(-stroke_width, stroke_width+1):
            for adj2 in range(-stroke_width, stroke_width+1):
                draw.text((x+adj, y+adj2), text, font=font_obj, fill=outline_color)
        draw.text((x, y), text, font=font_obj, fill=color)
        
        return ImageClip(np.array(img)).set_duration(float(duration)).set_fps(24)

    print_progress(start_time, "Creating subtitles", total_steps, 5)
    subtitle_clips = []
    for text, start, end in story_output.subtitle_script:
        if end > duration:
            break
        
        # Create text clip using PIL
        txt_clip = create_text_clip(
            text, 
            duration=end-start, 
            size=(base_clip.w, 100), # Height for subtitle area
            fontsize=30
        )
        
        txt_clip = txt_clip.set_position(('center', 0.7), relative=True)
        txt_clip = txt_clip.set_start(start)
        txt_clip = txt_clip.crossfadein(0.2).crossfadeout(0.2)
        subtitle_clips.append(txt_clip)
    
    print(f"      Base clip: {type(base_clip)} Duration: {base_clip.duration} FPS: {base_clip.fps}")
    
    final = CompositeVideoClip([base_clip] + subtitle_clips)
    final.duration = float(duration)
    final.fps = 24.0
    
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
    
    final.write_videofile(
        output_path,
        fps=24,
        codec='libx264',
        preset='ultrafast',
        logger='bar',
    )
    
    elapsed_total = time.time() - start_time
    print(f"      Completed in {elapsed_total:.1f}s", flush=True)
    
    base_clip.close()
    if audio_path and os.path.exists(audio_path):
        try:
            audio_clip.close()
        except:
            pass
    
    return output_path
