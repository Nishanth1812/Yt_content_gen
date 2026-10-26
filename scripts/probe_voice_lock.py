"""Prove the single-call narration fixes the voice drift, and mint a voice anchor.

The pipeline used to call the TTS API once per narration segment, so every
segment re-rolled the synthetic voice (measured MFCC drift 0.43-0.82 against a
0.15 threshold). This script:

  1. synthesises a long narration in ONE call,
  2. slices it into sentence-sized windows the way the pipeline does,
  3. measures the drift between those windows,
  4. compares it against the same text synthesised as separate calls,
  5. mints a persistent voice anchor at assets/audio/voice_anchor.wav so the
     segmented fallback path can pin the same timbre.

Run:  .venv-impl\\Scripts\\python.exe scripts/probe_voice_lock.py
"""
from __future__ import annotations

import json
import os
import sys
import wave
from pathlib import Path

import numpy as np
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    key, _, value = line.partition("=")
    os.environ.setdefault(key.strip(), value.strip())

API_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
MODEL = os.getenv("OPENROUTER_TTS_MODEL", "fish-audio/s2.1-pro-free:free")
ENDPOINT = "https://openrouter.ai/api/v1/audio/speech"

ANCHOR_DIR = ROOT / "assets" / "audio"
ANCHOR_PATH = ANCHOR_DIR / "voice_anchor.wav"
ANCHOR_TEXT_PATH = ANCHOR_DIR / "voice_anchor.txt"

NARRATION = (
    "The elevator skipped a floor and nobody said a word. "
    "The camera kept rolling. "
    "Then the timestamp on the footage changed by itself. "
    "Nobody could explain it. "
    "The same hallway appeared twice in a row. "
    "And the camera never actually stopped. "
    "Would you step inside?"
)

ANCHOR_TEXT = (
    "The office rules were posted clearly on the wall. "
    "Everyone read them twice. "
    "Then somebody found the third page."
)


def synth(text: str, tag: str) -> Path:
    out = ROOT / "output" / "voice_probe"
    out.mkdir(parents=True, exist_ok=True)
    response = requests.post(
        ENDPOINT,
        headers={
            "Authorization": f"Bearer {API_KEY}",
            "Content-Type": "application/json",
        },
        json={"model": MODEL, "input": text, "response_format": "mp3"},
        timeout=300,
    )
    if response.status_code != 200:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")
    path = out / f"{tag}.mp3"
    path.write_bytes(response.content)
    return path


def to_wav(src: Path, dst: Path) -> Path:
    import subprocess

    ffmpeg = shutil_which("ffmpeg")
    subprocess.run(
        [ffmpeg, "-y", "-v", "error", "-i", str(src), "-ar", "22050", "-ac", "1", str(dst)],
        check=True,
        capture_output=True,
    )
    return dst


def shutil_which(name: str) -> str:
    import shutil

    found = shutil.which(name)
    if found:
        return found
    known = Path(
        r"C:\Users\Devab\AppData\Local\Microsoft\WinGet\Packages"
        r"\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
        r"\ffmpeg-7.1.1-full_build\bin"
    ) / f"{name}.exe"
    if known.is_file():
        return str(known)
    raise RuntimeError(f"{name} not found")


def slice_windows(path: Path, count: int) -> list[Path]:
    """Cut an audio file into `count` equal windows, the way beats are cut."""
    import librosa
    import soundfile as sf

    data, rate = librosa.load(str(path), sr=22050, mono=True)
    if len(data) < count * 1000:
        return [path]
    edges = np.linspace(0, len(data), count + 1).astype(int)
    windows: list[Path] = []
    for index in range(count):
        chunk = data[edges[index] : edges[index + 1]]
        if len(chunk) < 1000:
            continue
        target = path.with_name(f"{path.stem}_w{index}.wav")
        sf.write(str(target), chunk, rate, subtype="PCM_16")
        windows.append(target)
    return windows


def main() -> int:
    if not API_KEY:
        print("OPENROUTER_API_KEY is not set")
        return 1

    print(f"model: {MODEL}\n")

    print("[1] one call for the whole narration")
    single = synth(NARRATION, "single")
    single_wav = to_wav(single, single.with_suffix(".wav"))
    single_windows = slice_windows(single_wav, 6)

    print("[2] the same text as separate calls")
    sentences = [s.strip() for s in NARRATION.split(". ") if s.strip()]
    segment_wavs: list[Path] = []
    for index, sentence in enumerate(sentences):
        path = synth(sentence, f"seg{index}")
        segment_wavs.append(to_wav(path, path.with_suffix(".wav")))

    from pipeline.audio.voice_lock import measure_segment_drift

    single_report = measure_segment_drift(single_windows)
    segmented_report = measure_segment_drift(segment_wavs)
    print(f"\n  single call   : {len(single_windows)} windows, drift {single_report.score:.4f} "
          f"(max {single_report.max_distance:.4f})")
    print(f"  separate calls: {len(segment_wavs)} segments, drift {segmented_report.score:.4f} "
          f"(max {segmented_report.max_distance:.4f})")
    print(f"  threshold     : 0.15")

    print("\n[3] minting the voice anchor")
    ANCHOR_DIR.mkdir(parents=True, exist_ok=True)
    anchor = synth(ANCHOR_TEXT, "anchor")
    anchor_wav = to_wav(anchor, ANCHOR_PATH)
    ANCHOR_TEXT_PATH.write_text(ANCHOR_TEXT, encoding="utf-8")
    print(f"  {anchor_wav} ({anchor_wav.stat().st_size} bytes)")
    print(f"  {ANCHOR_TEXT_PATH}")

    verdict = {
        "single_call_drift": round(single_report.score, 4),
        "per_segment_drift": round(segmented_report.score, 4),
        "threshold": 0.15,
        "single_call_passes": single_report.passed,
        "per_segment_passes": segmented_report.passed,
        "improvement_factor": (
            round(segmented_report.score / single_report.score, 2)
            if single_report.score > 0
            else None
        ),
    }
    print("\n" + json.dumps(verdict, indent=2))
    return 0 if single_report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
