"""End-to-end proof: design system -> ASS -> ffmpeg render -> measured frames.

Builds a short synthetic video with karaoke captions and verifies the spoken
word is painted in the accent colour while the unspoken words stay base white.

Run:  .venv-impl\\Scripts\\python.exe scripts/verify_caption_pipeline.py
"""
from __future__ import annotations

import json
import shutil
import sys
import wave
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline.design_system import (  # noqa: E402
    CaptionStyle,
    WordTiming,
    chunk_words,
    get_theme,
    write_ass,
)
from pipeline.render.ffmpeg_renderer import (  # noqa: E402
    RenderOptions,
    render_short,
)
from pipeline.render.shot_plan import Shot, ShotPlan  # noqa: E402

OUT = ROOT / "output" / "verify_captions"
if OUT.exists():
    shutil.rmtree(OUT, ignore_errors=True)
OUT.mkdir(parents=True, exist_ok=True)

FPS = 30
DURATION = 4.0


def make_plate(path: Path, top: tuple[int, int, int], bottom: tuple[int, int, int]) -> None:
    """A vertical gradient plate so the caption has something to sit on."""
    width, height = 1080, 1920
    image = Image.new("RGB", (width, height))
    pixels = image.load()
    for y in range(height):
        t = y / (height - 1)
        colour = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        for x in range(width):
            pixels[x, y] = colour
    image.save(path)


def make_audio(path: Path, seconds: float) -> None:
    rate = 48000
    frames = int(rate * seconds)
    t = np.linspace(0, seconds, frames, endpoint=False)
    wave_data = (0.2 * np.sin(2 * np.pi * 220 * t) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(wave_data.tobytes())


def accent_pixels(image: Image.Image) -> int:
    """Count pixels close to the gold accent #FFD700."""
    data = np.asarray(image.convert("RGB")).astype(int)
    band = data[820:1180, :, :]
    target = np.array([255, 215, 0])
    distance = np.abs(band - target).sum(axis=2)
    return int((distance < 90).sum())


def base_pixels(image: Image.Image) -> int:
    """Count near-white pixels in the caption band."""
    data = np.asarray(image.convert("RGB")).astype(int)
    band = data[820:1180, :, :]
    distance = np.abs(band - np.array([255, 255, 255])).sum(axis=2)
    return int((distance < 90).sum())


def main() -> int:
    theme = get_theme("default")
    plate_a = OUT / "plate_a.png"
    plate_b = OUT / "plate_b.png"
    make_plate(plate_a, (36, 48, 72), (10, 14, 24))
    make_plate(plate_b, (72, 36, 48), (18, 8, 12))
    audio = OUT / "voice.wav"
    make_audio(audio, DURATION)

    words = [
        WordTiming("THE", 0.20, 0.70),
        WordTiming("ELEVATOR", 0.70, 1.60),
        WordTiming("SKIPPED", 1.60, 2.40),
        WordTiming("A", 2.40, 2.70),
        WordTiming("FLOOR", 2.70, 3.40),
        WordTiming("NOBODY", 3.40, 4.00),
    ]
    cards = chunk_words(words, theme.caption)
    print(f"caption cards: {len(cards)}")
    for card in cards:
        print(f"  {card.start:5.2f}-{card.end:5.2f}  {card.text!r}  lines={card.line_count(theme.caption)}")

    ass_path = OUT / "captions.ass"
    write_ass(cards, ass_path, theme, hook_text="THE ELEVATOR SKIPPED A FLOOR")
    print(f"\nASS written to {ass_path.name} ({ass_path.stat().st_size} bytes)")

    plan = ShotPlan(
        shots=(
            Shot(asset_path=str(plate_a), start=0.0, end=2.0, motion="push_in", transition="cut", grade="default"),
            Shot(asset_path=str(plate_b), start=2.0, end=4.0, motion="pan_right", transition="crossfade", grade="warm"),
        ),
        duration=DURATION,
    )
    problems = plan.validate()
    print(f"plan problems: {problems or 'none'}")

    output = OUT / "preview.mp4"
    result = render_short(
        plan,
        audio,
        output,
        ass_path=ass_path,
        options=RenderOptions(crf=20, preset="veryfast"),
        progress=lambda message: print(f"  [render] {message}"),
    )
    print(f"\nrendered: {result.output_path}")
    print(f"  {result.width}x{result.height} @ {result.fps} fps, {result.duration_seconds:.2f}s, audio={result.has_audio}")
    print(f"  warnings: {result.warnings or 'none'}")

    # Sample frames and count accent vs base pixels in the caption band.
    ffmpeg = shutil.which("ffmpeg") or (
        r"C:\Users\Devab\AppData\Local\Microsoft\WinGet\Packages"
        r"\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
        r"\ffmpeg-7.1.1-full_build\bin\ffmpeg.exe"
    )
    import subprocess

    samples = {}
    for label, timestamp in (("early", 0.45), ("mid", 1.00), ("late", 2.90)):
        frame = OUT / f"frame_{label}.png"
        subprocess.run(
            [ffmpeg, "-y", "-v", "error", "-ss", str(timestamp), "-i", str(output), "-frames:v", "1", str(frame)],
            check=True,
        )
        image = Image.open(frame)
        accent = accent_pixels(image)
        base = base_pixels(image)
        samples[label] = {"accent": accent, "base": base}
        print(f"  frame {label} @ {timestamp}s: accent(gold)={accent}px  base(white)={base}px")

    ok = True
    if samples["early"]["accent"] == 0:
        print("\nFAIL: no accent pixels in the first caption window")
        ok = False
    if samples["late"]["accent"] <= samples["early"]["accent"]:
        print("\nFAIL: accent pixels did not grow as the narration advanced")
        ok = False
    if samples["early"]["base"] == 0:
        print("\nFAIL: no base-coloured caption pixels")
        ok = False

    print("\nRESULT:", "PASS" if ok else "FAIL")
    print(json.dumps(samples, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
