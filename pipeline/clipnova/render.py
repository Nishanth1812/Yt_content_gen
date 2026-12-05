"""ClipNova clip rendering — create vertical 9:16 gaming clips.

Combines gameplay footage, a blurred background, a hook text overlay, and
(optionally) a commentary voiceover into a Shorts-ready clip. All overlays
are rendered with PIL to avoid a moviepy ImageMagick dependency.
"""

import shutil
import tempfile
from dataclasses import dataclass

import numpy as np
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from pipeline.clipnova.highlights import HighlightWindow
from core.subprocess_runner import run_checked, SubprocessFailed, SubprocessTimeout


class RenderError(Exception):
    """A media operation failed to produce a usable render."""


BUNDLED_HOOK_FONT = Path(__file__).parent / "fonts" / "Montserrat-Variable.ttf"


@dataclass(frozen=True)
class HookLayout:
    lines: tuple[str, ...]
    boxes: tuple[tuple[int, int, int, int], ...]
    font_path: Path
    font_size: int


def layout_hook(text: str, width: int, height: int) -> HookLayout:
    """Measure a centered hook, splitting long tokens into safe line boxes."""
    if width <= 0 or height <= 0:
        raise ValueError("hook dimensions must be positive")
    font = ImageFont.truetype(str(BUNDLED_HOOK_FONT), 64)
    from fontTools.ttLib import TTFont
    cmap = set().union(*(table.cmap.keys() for table in TTFont(str(BUNDLED_HOOK_FONT))["cmap"].tables))
    for char in text:
        if char.strip() and ord(char) not in cmap:
            raise RenderError(f"unsupported glyph: U+{ord(char):04X}")
    max_width, max_height = int(width * .92), int(height * .9)
    size = 64
    while size > 8:
        font = ImageFont.truetype(str(BUNDLED_HOOK_FONT), size)
        pieces: list[str] = []
        for word in text.split():
            piece = ""
            for char in word:
                candidate = piece + char
                if font.getlength(candidate) <= max_width or not piece:
                    piece = candidate
                else:
                    pieces.append(piece)
                    piece = char
            if piece:
                pieces.append(piece)
        lines: list[str] = []
        current = ""
        for word in pieces:
            candidate = f"{current} {word}".strip()
            if font.getlength(candidate) <= max_width:
                current = candidate
            else:
                if current: lines.append(current)
                current = word
        if current: lines.append(current)
        line_h = size + 8
        if lines and len(lines) * line_h <= max_height:
            boxes = tuple(((width - int(font.getlength(line))) // 2, i * line_h,
                           (width + int(font.getlength(line))) // 2, i * line_h + line_h)
                          for i, line in enumerate(lines))
            return HookLayout(tuple(lines), boxes, BUNDLED_HOOK_FONT, size)
        size -= 1
    raise RenderError("hook text cannot fit safe rectangle")


def _run_media(command, output_path, label):
    try:
        output_path.unlink(missing_ok=True)
        run_checked(command, timeout_s=300, label=label)
    except (SubprocessFailed, SubprocessTimeout, OSError) as exc:
        raise RenderError(f"{label}: {exc}") from exc
    if not output_path.is_file() or output_path.stat().st_size == 0:
        raise RenderError(f"{label}: missing or empty output: {output_path}")
    return True

# MoviePy 1.x still reads this Pillow alias, removed in Pillow 10+.
if not hasattr(Image, "ANTIALIAS"):
    Image.ANTIALIAS = Image.LANCZOS


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    """Load bundled typography independent of host-installed fonts."""
    return ImageFont.truetype(str(BUNDLED_HOOK_FONT), size)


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


def _hook_overlay(
    text: str,
    width: int,
    height: int,
    font_size: int = 64,
    top_margin: int = 280,
) -> np.ndarray:
    """Render a bold full-width hook banner in the top safe area."""
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    font = _load_font(font_size, bold=True)
    padding = 18
    max_width = int(width * 0.92)
    layout = layout_hook(text, max_width - padding * 2, max(1, height - top_margin))
    font = _load_font(layout.font_size, bold=True)
    lines = list(layout.lines)
    if not lines:
        return np.asarray(overlay)

    line_height = font_size + 12
    y_start = top_margin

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

    layers = ([background] if background is not None else []) + [foreground]
    layers.extend(overlay_clips)
    return CompositeVideoClip(layers, size=background.size)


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


def _segment_bounds(
    highlight: HighlightWindow | None,
    source_duration: float,
    max_duration: float,
) -> tuple[float, float]:
    """Compute the (start, end) segment to cut, hard-capped at max_duration."""
    start = highlight.start if highlight else 0.0
    if highlight and highlight.end > start:
        end = min(highlight.end, source_duration)
    else:
        end = source_duration  # whole-clip fallback
    end = min(end, start + max_duration)
    return max(0.0, start), max(start + 0.01, end)


def _extract_audio_segment(
    source_path: Path,
    start: float,
    end: float,
    output_path: Path,
) -> bool:
    """Cut the game audio for [start, end) to ``output_path`` via ffmpeg."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RenderError("audio extraction: ffmpeg not found")
    return _run_media(
        [
            ffmpeg,
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source_path),
            "-ss",
            f"{start:.3f}",
            "-t",
            f"{end - start:.3f}",
            "-vn",
            "-acodec",
            "pcm_s16le",
            "-ar",
            "44100",
            "-ac",
            "2",
            str(output_path),
        ],
        output_path, "audio extraction",
    )


def _mux_video_audio(
    video_path: Path,
    audio_path: Path | None,
    output_path: Path,
) -> bool:
    """Mux a rendered video with an optional audio track via ffmpeg."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RenderError("video mux: ffmpeg not found")
    command = [ffmpeg, "-nostdin", "-loglevel", "error", "-y", "-i", str(video_path)]
    if audio_path is not None:
        command += ["-i", str(audio_path)]
    command += [
        "-map",
        "0:v:0",
        "-c:v",
        "copy",
    ]
    if audio_path is not None:
        command += ["-map", "1:a:0", "-c:a", "aac", "-b:a", "192k", "-shortest"]
    command += [str(output_path)]
    return _run_media(command, output_path, "video mux")


def create_viral_gaming_clip(
    source_path: Path,
    output_path: Path,
clip_id: str,
    highlight: HighlightWindow | None = None,
    hook_text: str | None = None,
    voiceover_path: Path | None = None,
        game_audio_volume: float = 0.25,
        voice_volume: float = 1.0,
        max_duration: float = 30.0,
        target_resolution: tuple[int, int] = (1080, 1920),
    add_engagement_overlays: bool = True,
) -> Path:
    """Create a vertical 9:16 gaming clip from a source video.

    Args:
        source_path: Path to the staged gameplay file.
        output_path: Where to write the rendered clip.
        clip_id: Identifier used for log messages.
        highlight: Optional window to cut from the source.
        hook_text: Hook banner text (defaults to a clip-specific phrase).
        voiceover_path: Optional commentary audio to mix over the game audio.
        game_audio_volume: Volume multiplier for the original game audio.
        voice_volume: Volume multiplier for the voiceover track.
        max_duration: Hard cap on the rendered clip length in seconds.
        target_resolution: (width, height) of the output.
        add_engagement_overlays: Whether to include subscribe/watermark bars.

    Returns:
        Path to the rendered clip (``output_path``).
    """
    from moviepy.editor import VideoFileClip

    width, height = target_resolution
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with VideoFileClip(str(source_path)) as source:
        start, end = _segment_bounds(highlight, source.duration, max_duration)
        segment = source.subclip(start, end)

        # Foreground uses a full-cover crop, so a background would be invisible.
        full_cover = True
        background = None

        # Fit the full source frame into the vertical canvas so gameplay HUDs
        # and facecams remain visible instead of enlarging a narrow center crop.
        fw, fh = segment.size
        target_aspect = width / height
        if fw / fh > target_aspect:
            foreground = segment.resize(width=width)
        else:
            foreground = segment.resize(height=height)
        foreground = foreground.set_position(("center", "center"))

        # Video only: moviepy renders frames + overlays. Audio is mixed and
        # muxed afterwards with ffmpeg to avoid moviepy's Windows temp-audio
        # locking bug.
        overlays: list = []
        hook = hook_text or f"{clip_id} - viral moment"
        hook_array = _hook_overlay(hook, width, height)
        overlays.append(_make_clip(hook_array, 0.0, min(3.0, foreground.duration), width, height))

        if add_engagement_overlays:
            overlays.append(_build_watermark(width, height, foreground.duration))

        composite = _vertical_composite(foreground, background, overlays)

        temp_video: Path | None = None
        temp_audio: Path | None = None
        try:
            with tempfile.TemporaryDirectory(dir=output_path.parent) as temp_dir:
                temp_video = Path(temp_dir) / "video_only.mp4"
                try:
                    composite.write_videofile(
                        str(temp_video),
                        codec="libx264",
                        audio=False,
                        bitrate="4000k",
                        fps=30,
                        preset="medium",
                        threads=4,
                        logger=None,
                    )
                except Exception as exc:
                    raise RenderError(f"Clip render failed for {clip_id}: {exc}") from exc

                # Audio: duck the game audio under the voiceover (if any).
                has_audio = False
                if voiceover_path is not None:
                    from pipeline.clipnova.voiceover import mix_audio_files

                    temp_audio = Path(temp_dir) / "mixed.mp3"
                    if mix_audio_files(
                        source_path,
                        voiceover_path,
                        temp_audio,
                        game_volume=game_audio_volume,
                        voice_volume=voice_volume,
                    ):
                        has_audio = True
                if not has_audio:
                    temp_audio = Path(temp_dir) / "game.wav"
                    if _extract_audio_segment(source_path, start, end, temp_audio):
                        has_audio = True

                if not _mux_video_audio(
                    temp_video,
                    temp_audio if has_audio else None,
                    output_path,
                ):
                    raise RenderError(f"Clip mux failed for {clip_id}")
        finally:
            try:
                composite.close()
            except Exception:
                pass

    return output_path


def _build_watermark(width: int, height: int, duration: float):
    """Small semi-transparent watermark bar in the bottom safe area."""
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
    return clip.set_position(("center", height - 480))
