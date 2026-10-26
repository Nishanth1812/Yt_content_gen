"""Prove the karaoke highlight lands on the SPOKEN word, not the past ones.

Renders the same three-word card with the current word in the middle, then
samples the accent pixels and the base pixels so the highlight can be located
relative to the card.

Run:  .venv-impl\\Scripts\\python.exe scripts\\check_karaoke_word.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline.design_system import (  # noqa: E402
    WordTiming,
    chunk_words,
    ensure_fonts,
    get_theme,
    write_ass,
)

FFMPEG = (
    r"C:\Users\Devab\AppData\Local\Microsoft\WinGet\Packages"
    r"\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
    r"\ffmpeg-7.1.1-full_build\bin\ffmpeg.exe"
)

GOLD = np.array([255, 215, 0])
WHITE = np.array([255, 255, 255])


def near(patch: np.ndarray, target: np.ndarray, tol: int = 80) -> np.ndarray:
    return np.abs(patch - target).sum(axis=2) < tol


def render(ass: Path, fonts: bool, timestamp: float, out: Path) -> np.ndarray:
    video_filter = f"ass={ass.name}" + (":fontsdir=." if fonts else "")
    subprocess.run(
        [
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=0x181c24:s=1080x1920:r=30:d=6",
            "-ss", f"{timestamp:.3f}",
            "-vf", video_filter,
            "-frames:v", "1",
            str(out),
        ],
        check=True,
        capture_output=True,
        cwd=str(ass.parent),
    )
    return np.asarray(Image.open(out).convert("RGB")).astype(int)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="karaoke_"))
    theme = get_theme("default")
    words = [
        WordTiming("SILENCE", 0.20, 1.00),
        WordTiming("IS", 1.00, 1.40),
        WordTiming("GOLD", 1.40, 2.00),
    ]
    cards = chunk_words(words, theme.caption)
    if len(cards) != 1:
        print(f"expected one card, got {len(cards)}")
        return 1
    ass = tmp / "captions.ass"
    write_ass(cards, ass, theme)
    fonts = bool(ensure_fonts(auto_fetch=False))

    print("card:", cards[0].text, f"{cards[0].start:.2f}-{cards[0].end:.2f}")
    print()
    for label, timestamp in (
        ("t=0.30 (word 1 speaking)", 0.30),
        ("t=1.10 (word 2 speaking)", 1.10),
        ("t=1.60 (word 3 speaking)", 1.60),
    ):
        out = tmp / f"frame_{label[1:4]}.png"
        frame = render(ass, fonts, timestamp, out)
        band = frame[880:1060, :, :]
        gold = near(band, GOLD)
        white = near(band, WHITE)
        gx = np.nonzero(gold)[1]
        print(
            f"  {label:28s} gold px={int(gold.sum()):6d}  white px={int(white.sum()):6d}"
            + (f"  gold spans x {gx.min()}-{gx.max()}" if len(gx) else "  (no gold)")
        )
        Image.open(out).convert("RGB").crop((150, 870, 930, 1050)).save(
            tmp / f"crop_{label[1:4]}.png"
        )

    print(f"\nframes in {tmp}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
