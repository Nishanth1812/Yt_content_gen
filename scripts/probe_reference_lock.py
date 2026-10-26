"""Does OpenRouter's Fish endpoint honour `input_references`?

The pipeline pins a voice by passing a reference clip with every synthesis
request. If the proxy ignores it, the anchor buys nothing and the single-call
strategy is the only reliable lock.

Test: synthesise the SAME text three times with no reference, then three
times WITH the anchor as a reference, and compare the speaker similarity
inside each group.

Run:  .venv-impl\\Scripts\\python.exe scripts/probe_reference_lock.py
"""
from __future__ import annotations

import base64
import json
import os
import sys
from itertools import combinations
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    key, _, value = line.partition("=")
    os.environ.setdefault(key.strip(), value.strip())

import requests
from resemblyzer import VoiceEncoder, preprocess_wav

API_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
MODEL = os.getenv("OPENROUTER_TTS_MODEL", "fish-audio/s2.1-pro-free:free")
ENDPOINT = "https://openrouter.ai/api/v1/audio/speech"
ANCHOR = ROOT / "assets" / "audio" / "voice_anchor.wav"

TEXT = (
    "The office rules were posted clearly on the wall. "
    "Everyone read them twice. "
    "Then somebody found the third page."
)

OUT = ROOT / "output" / "voice_probe"
OUT.mkdir(parents=True, exist_ok=True)

encoder = VoiceEncoder()


def synth(tag: str, with_reference: bool) -> Path:
    payload: dict = {"model": MODEL, "input": TEXT, "response_format": "mp3"}
    if with_reference:
        data = base64.b64encode(ANCHOR.read_bytes()).decode("ascii")
        payload["input_references"] = [
            {"type": "input_audio", "input_audio": {"data": f"data:audio/wav;base64,{data}"}}
        ]
    response = requests.post(
        ENDPOINT,
        headers={"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"},
        json=payload,
        timeout=300,
    )
    if response.status_code != 200:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:400]}")
    path = OUT / f"{tag}.mp3"
    path.write_bytes(response.content)
    return path


def to_wav(src: Path) -> Path:
    import subprocess

    ffmpeg = (
        r"C:\Users\Devab\AppData\Local\Microsoft\WinGet\Packages"
        r"\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
        r"\ffmpeg-7.1.1-full_build\bin\ffmpeg.exe"
    )
    target = src.with_suffix(".wav")
    subprocess.run(
        [ffmpeg, "-y", "-v", "error", "-i", str(src), "-ar", "16000", "-ac", "1", str(target)],
        check=True,
        capture_output=True,
    )
    return target


def embed(path: Path) -> np.ndarray:
    return encoder.embed_utterance(preprocess_wav(path))


def cosine(a, b) -> float:
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))


def main() -> int:
    if not API_KEY:
        print("OPENROUTER_API_KEY is not set")
        return 1
    if not ANCHOR.is_file():
        print(f"anchor missing: {ANCHOR}")
        return 1

    anchor_vec = embed(ANCHOR)

    groups: dict[str, list[Path]] = {}
    for label, use_ref in (("no_reference", False), ("with_reference", True)):
        paths = []
        for index in range(3):
            path = synth(f"{label}_{index}", use_ref)
            paths.append(to_wav(path))
        groups[label] = paths

    print("\nspeaker similarity between three calls of the SAME text")
    print()
    for label, paths in groups.items():
        vectors = [embed(p) for p in paths]
        sims = [cosine(vectors[i], vectors[j]) for i, j in combinations(range(3), 2)]
        anchor_sims = [cosine(anchor_vec, v) for v in vectors]
        print(
            f"  {label:<16} pairwise min={min(sims):.3f} mean={np.mean(sims):.3f} max={max(sims):.3f}"
            f"   vs anchor mean={np.mean(anchor_sims):.3f}"
        )

    print(
        json.dumps(
            {
                "interpretation": (
                    "if with_reference pairwise similarity is much higher than no_reference, "
                    "the proxy honours input_references and the anchor pins the voice"
                ),
                "reference_honoured": None,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
