"""ClipNova clip rendering — create vertical 9:16 gaming clips.

Combines gameplay footage, a blurred background, kinetic captions, and a hook
text overlay into a Shorts-ready clip. All overlays are rendered with PIL to
avoid a moviepy ImageMagick dependency.
"""

import numpy as np
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from pipeline.clipnova.captions import CaptionCue
from pipeline.clipnova.highlights import HighlightWindow


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    """Load a readable system font or fall back to the default bitmap font."""
    names = (
        ["arialbd.ttf", "DejaVuSans-Bold.ttf", "Verdana-Bold.ttf"]
        if bold
        else ["arial.ttf", "DejaVuSans.ttf", "Verdana.ttf"]
    )
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _wrap_text(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    """Wrap text to fit ``max_width`` pixels using the given font."""
    words = text.split()
    if not words:
        return [""]
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if font.getbbox(candidate)[2] <= max_width or not current:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _caption_overlay(
    cue: CaptionCue,
    width: int,
    height: int,
    font_size: int = 40,
) -> np.ndarray:
    """Render a full-frame RGBA overlay for one caption cue."""
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    font = _load_font(font_size, bold=True)
    padding = 12
    max_width = int(width * 0.92)
    lines = _wrap_text(cue.text, font, max_width - padding * 2)
    if not lines:
        return np.asarray(overlay)

    line_height = font_size + 10
    block_height = line_height * len(lines)
    y_start = height - block_height - 140  # keep clear of UI, above bottom

    for index, line in enumerate(lines):
        bbox = draw.textbbox((0, 0), line, font=font)
        text_width = bbox[2] - bbox[0]
        x = (width - text_width) // 2
        y = y_start + index * line_height

        # Rounded translucent backing bar
        draw.rounded_rectangle(
            (x - padding, y - 8, x + text_width + padding, y + font_size + 8),
            radius=10,
            fill=(0, 0, 0, 150),
        )
        # Soft outline for contrast on bright gameplay
        for dx in (-2, 2):
            for dy in (-2, 2):
                draw.text((x + dx, y + dy), line, font=font, fill=(0, 0, 0, 255))
        draw.text((x, y), line, font=font, fill=(255, 255, 255, 255))

    return np.asarray(overlay)


def _hook_overlay(
    text: str,
    width: int,
    height: int,
    font_size: int = 64,
) -> np.ndarray:
    """Render a bold full-width hook banner near the top."""
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    font = _load_font(font_size, bold=True)
    padding = 18
    max_width = int(width * 0.96)
    lines = _wrap_text(text, font, max_width - padding * 2)
    if not lines:
        return np.asarray(overlay)

    line_height = font_size + 12
    y_start = 40

    for index, line in enumerate(lines):
        bbox = draw.textbbox((0, 0), line, font=font)
        text_width = bbox[2] - bbox[0]
        x = (width - text_width) // 2
        y = y_start + index * line_height

        draw.rounded_rectangle(
            (x - padding, y - 10, x + text_width + padding, y + font_size + 10),
            radius=14,
            fill=(255, 80, 0, 220),
        )
        for dx in (-2, 2):
            for dy in (-2, 2):
                draw.text((x + dx, y + dy), line, font=font, fill=(0, 0, 0, 255))
        draw.text((x, y), line, font=font, fill=(255, 255, 255, 255))

    return np.asarray(overlay)


def _vertical_composite(
    foreground: "VideoFileClip",
    background: "VideoFileClip",
    overlay_clips: list["ImageClip"],
) -> "CompositeVideoClip":
    """Stack blurred bg + gameplay + overlays into one composite."""
    from moviepy.editor import CompositeVideoClip

    layers = [background, foreground]
    layers.extend(overlay_clips)
    return CompositeVideoClip(layers, size=foreground.size)


def _make_clip(
    overlay_array: np.ndarray,
    start: float,
    duration: float,
    width: int,
    height: int,
) -> "ImageClip":
    """Wrap a cached RGBA overlay as a timed, positioned ImageClip."""
    from moviepy.editor import ImageClip

    clip = ImageClip(overlay_array, transparent=True).set_start(start)
    clip = clip.set_duration(max(0.0, duration - start))
    clip = clip.set_position(("center", "center"))
    return clip


def create_viral_gaming_clip(
    source_path: Path,
    output_path: Path,
    clip_id: str,
    highlight: HighlightWindow | None = None,
    captions: list[CaptionCue] | None = None,
    hook_text: str | None = None,
    target_resolution: tuple[int, int] = (1080, 1920),
    add_engagement_overlays: bool = True,
) -> Path:
    """Create a vertical 9:16 gaming clip from a source video.

    Args:
        source_path: Path to the staged gameplay file.
        output_path: Where to write the rendered clip.
        clip_id: Identifier used for log messages.
        highlight: Optional window to cut from the source.
        captions: Timed caption cues to burn in.
        hook_text: Hook banner text (defaults to a clip-specific phrase).
        target_resolution: (width, height) of the output.
        add_engagement_overlays: Whether to include subscribe/watermark bars.

    Returns:
        Path to the rendered clip (``output_path``) or the source when the
        render fails and no edit is required.
    """
    from moviepy.editor import AudioFileClip, VideoFileClip

    width, height = target_resolution
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with VideoFileClip(str(source_path)) as source:
        start = highlight.start if highlight else 0.0
        end = min(highlight.end if highlight else source.duration, source.duration)
        segment = source.subclip(max(0.0, start), max(start + 0.01, end))

        # Blurred background: scaled to fill, heavy gaussian blur.
        background = segment.resize((width, height)).fl_image(
            lambda frame: np.asarray(
                Image.fromarray(frame).filter(ImageFilter.GaussianBlur(radius=14))
            )
        )
        background = background.fl_image(
            lambda frame: (frame * 0.45 + np.zeros_like(frame)).astype(np.uint8)
        )

        # Foreground: center-crop to 9:16 then resize to target.
        fw, fh = segment.size
        target_aspect = width / height
        if fw / fh > target_aspect:
            new_w = int(fh * target_aspect)
            x0 = (fw - new_w) // 2
            foreground = segment.crop(x1=x0, y1=0, x2=x0 + new_w, y2=fh)
        else:
            new_h = int(fw / target_aspect)
            y0 = (fh - new_h) // 2
            foreground = segment.crop(x1=0, y1=y0, x2=fw, y2=y0 + new_h)
        foreground = foreground.resize((width, height))

        # Audio: use the segment's own audio (game sound + commentary).
        audio = segment.audio
        if audio is not None:
            foreground = foreground.set_audio(audio)

        # Overlays.
        overlays: list = []
        if captions:
            for cue in captions:
                cue_start = max(0.0, cue.start - start)
                cue_end = min(cue.end - start, foreground.duration)
                if cue_end <= cue_start:
                    continue
                array = _caption_overlay(cue, width, height)
                overlays.append(_make_clip(array, cue_start, cue_end, width, height))

        hook = hook_text or f"{clip_id} - viral moment"
        hook_array = _hook_overlay(hook, width, height)
        overlays.append(_make_clip(hook_array, 0.0, min(3.0, foreground.duration), width, height))

        if add_engagement_overlays:
            overlays.append(_build_watermark(width, height, foreground.duration))

        composite = _vertical_composite(foreground, background, overlays)

        try:
            composite.write_videofile(
                str(output_path),
                codec="libx264",
                audio_codec="aac",
                bitrate="4000k",
                fps=30,
                preset="medium",
                threads=4,
                logger=None,
            )
        except Exception as exc:
            print(f"      Warning: Clip render failed for {clip_id}: {exc}")
            return Path(source_path)
        finally:
            try:
                composite.close()
            except Exception:
                pass

    return output_path


def _build_watermark(width: int, height: int, duration: float):
    """Small semi-transparent watermark bar at the bottom edge."""
    from moviepy.editor import ImageClip

    bar = Image.new("RGBA", (width, 90), (0, 0, 0, 0))
    draw = ImageDraw.Draw(bar)
    draw.rounded_rectangle((0, 10, width, 80), radius=0, fill=(0, 0, 0, 80))
    font = _load_font(28, bold=True)
    text = "  Subscribe for more  "
    bbox = draw.textbbox((0, 0), text, font=font)
    draw.text(
        ((width - (bbox[2] - bbox[0])) // 2, (90 - (bbox[3] - bbox[1])) // 2 - bbox[1]),
        text,
        font=font,
        fill=(255, 255, 255, 200),
    )
    clip = ImageClip(np.asarray(bar), transparent=True).set_duration(duration)
    return clip.set_position(("center", "bottom"))