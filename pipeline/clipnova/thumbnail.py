"""ClipNova thumbnail extraction and A/B accent variants."""

import shutil
import tempfile
from core.subprocess_runner import run_checked
from pathlib import Path

from PIL import Image, ImageEnhance, ImageFilter


def extract_clip_thumbnail(
    video_path: Path,
    output_path: Path,
    timestamp: float = 1.0,
) -> bool:
    """Extract an enhanced frame (hook banner is visible in the first 3s)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    frame_dir = Path(tempfile.mkdtemp(prefix=f".{output_path.stem}.frame-", dir=output_path.parent))
    frame_path = frame_dir / "frame.png"
    output_path.unlink(missing_ok=True)
    try:
        run_checked(
            [
                ffmpeg,
                "-nostdin",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                f"{max(0.0, timestamp):.3f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                str(frame_path),
            ],
            timeout_s=300, label="thumbnail extraction",
        )
        if not frame_path.exists():
            raise RuntimeError("ffmpeg did not produce a thumbnail frame")
        try:
            image = Image.open(frame_path).convert("RGB")
            image = ImageEnhance.Contrast(image).enhance(1.20)
            image = ImageEnhance.Color(image).enhance(1.10)
            image = image.filter(ImageFilter.SHARPEN)
            image.save(output_path, "JPEG", quality=95, optimize=True)
        except OSError:
            return False
    finally:
        frame_path.unlink(missing_ok=True)
        frame_dir.rmdir()
    return output_path.exists()


def generate_thumbnail_variants(
    base_thumbnail: Path,
    output_dir: Path,
    stem: str,
) -> list[Path]:
    """Write red and orange accent variants of a base thumbnail."""
    from PIL import ImageDraw

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []

    if not Path(base_thumbnail).exists():
        return saved

    base = Image.open(base_thumbnail).convert("RGB")
    width, height = base.size
    accents = {"red": (255, 80, 0), "orange": (255, 140, 0)}

    for name, color in accents.items():
        overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        bar_height = int(height * 0.18)
        draw.rectangle((0, height - bar_height, width, height), fill=color + (220,))
        combined = Image.alpha_composite(base.convert("RGBA"), overlay)
        path = output_dir / f"{stem}_thumbnail_{name}.jpg"
        combined.convert("RGB").save(path, "JPEG", quality=95, optimize=True)
        saved.append(path)

    return saved
