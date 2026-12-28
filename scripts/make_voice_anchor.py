"""Mint the persistent voice anchor that pins the narration voice.

The OpenRouter Fish endpoint honours `input_references`: passing the same
reference clip with every synthesis request took three calls of identical
text from 0.710 speaker similarity (the voice re-rolls) to 0.965, which is
the same-file ceiling.

This writes the anchor once so every later run starts from a known voice:

    assets/audio/voice_anchor.wav   44.1 kHz, 16-bit mono
    assets/audio/voice_anchor.txt   the exact words the clip contains

Run:  .venv-impl\\Scripts\\python.exe scripts/make_voice_anchor.py [--force]
"""
from __future__ import annotations

import argparse
import base64
import os
import subprocess
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    key, _, value = line.partition("=")
    os.environ.setdefault(key.strip(), value.strip())

API_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
MODEL = os.getenv("OPENROUTER_TTS_MODEL", "fish-audio/s2.1-pro-free:free")
ENDPOINT = "https://openrouter.ai/api/v1/audio/speech"

AUDIO_DIR = ROOT / "assets" / "audio"
WAV_PATH = AUDIO_DIR / "voice_anchor.wav"
TXT_PATH = AUDIO_DIR / "voice_anchor.txt"

# Neutral, declarative, emotionally flat: the anchor carries the TIMBRE, the
# story carries the performance.
ANCHOR_TEXT = (
    "The office rules were posted clearly on the wall. "
    "Everyone read them twice before the meeting started. "
    "Then somebody found a third page at the bottom of the stack. "
    "Nobody mentioned it again that afternoon."
)

FFMPEG = Path(
    os.environ.get("LOCALAPPDATA", "") + r"\Microsoft\WinGet\Packages"
    r"\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
    r"\ffmpeg-7.1.1-full_build\bin\ffmpeg.exe"
)


def ffmpeg_bin() -> str:
    found = os.environ.get("FFMPEG_BINARY") or shutil_which("ffmpeg")
    if found:
        return found
    if FFMPEG.is_file():
        return str(FFMPEG)
    raise SystemExit("ffmpeg not found")


def shutil_which(name: str) -> str:
    import shutil

    return shutil.which(name) or ""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="replace an existing anchor")
    args = parser.parse_args()

    if not API_KEY:
        print("OPENROUTER_API_KEY is not set")
        return 1
    if WAV_PATH.is_file() and not args.force:
        print(f"anchor already exists: {WAV_PATH} ({WAV_PATH.stat().st_size} bytes)")
        print("pass --force to replace it")
        return 0

    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    response = requests.post(
        ENDPOINT,
        headers={"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"},
        json={"model": MODEL, "input": ANCHOR_TEXT, "response_format": "mp3"},
        timeout=300,
    )
    if response.status_code != 200:
        print(f"synthesis failed: HTTP {response.status_code}: {response.text[:300]}")
        return 1

    raw = AUDIO_DIR / ".voice_anchor.raw.mp3"
    raw.write_bytes(response.content)

    temp = AUDIO_DIR / ".voice_anchor.tmp.wav"
    subprocess.run(
        [
            ffmpeg_bin(), "-y", "-v", "error",
            "-i", str(raw),
            "-ar", "44100", "-ac", "1", "-c:a", "pcm_s16le",
            str(temp),
        ],
        check=True,
    )
    os.replace(temp, WAV_PATH)
    raw.unlink(missing_ok=True)
    TXT_PATH.write_text(ANCHOR_TEXT, encoding="utf-8")

    print(f"wrote {WAV_PATH} ({WAV_PATH.stat().st_size} bytes)")
    print(f"wrote {TXT_PATH}")
    print(f"\nanchor text: {ANCHOR_TEXT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
