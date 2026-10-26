"""Probe: does the OpenRouter Fish TTS return a different voice on each call?

Run:  .venv-impl\Scripts\python.exe scripts/probe_tts_voice.py
Writes WAVs to a temp dir and prints an MFCC drift score between them.
"""
from __future__ import annotations

import json
import os
import sys
import wave
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Load .env without printing any secret.
for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    key, _, value = line.partition("=")
    os.environ.setdefault(key.strip(), value.strip())

API_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
MODEL = os.getenv("OPENROUTER_TTS_MODEL", "fish-audio/s2.1-pro-free:free")
ENDPOINT = "https://openrouter.ai/api/v1/audio/speech"
TEXT = "The elevator skipped a floor. Nobody said anything. Then the timestamp changed."

OUT = Path(os.environ.get("TEMP", ".")) / "tts_probe"
OUT.mkdir(parents=True, exist_ok=True)


def synth(tag: str, text: str) -> Path:
    payload = {
        "model": MODEL,
        "input": text,
        "response_format": "mp3",
    }
    response = requests.post(
        ENDPOINT,
        headers={
            "Authorization": f"Bearer {API_KEY}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=180,
    )
    if response.status_code != 200:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")
    path = OUT / f"{tag}.wav"
    path.write_bytes(response.content)
    return path


def to_wav(src: Path) -> Path:
    """Normalise whatever came back into a plain mono wav we can measure."""
    if src.suffix == ".wav":
        try:
            with wave.open(str(src), "rb") as handle:
                if handle.getsampwidth() == 2:
                    return src
        except wave.Error:
            pass
    import librosa
    import soundfile as sf

    data, rate = librosa.load(str(src), sr=22050, mono=True)
    target = src.with_name(src.stem + "_norm.wav")
    sf.write(str(target), data, rate, subtype="PCM_16")
    return target


def main() -> int:
    if not API_KEY:
        print("OPENROUTER_API_KEY is not set")
        return 1
    print(f"model: {MODEL}")
    try:
        paths = [synth(f"call{i}", TEXT) for i in range(1, 4)]
    except Exception as error:
        print(f"synthesis failed: {error}")
        return 1

    for path in paths:
        print(f"  wrote {path.name} ({path.stat().st_size} bytes)")

    import librosa
    import numpy as np
    from scipy.spatial.distance import cosine

    def mfcc_matrix(path: Path) -> np.ndarray:
        data, rate = librosa.load(str(path), sr=22050, mono=True)
        matrix = librosa.feature.mfcc(y=data, sr=rate, n_mfcc=20, hop_length=512, n_fft=1024)
        matrix = matrix - matrix.mean(axis=1, keepdims=True)
        return matrix

    normalised = [to_wav(path) for path in paths]
    matrices = [mfcc_matrix(path) for path in normalised]
    distances = []
    for first, second in zip(matrices, matrices[1:]):
        length = min(first.shape[1], second.shape[1])
        distance = float(cosine(first[:, :length].ravel(), second[:, :length].ravel()))
        distances.append(max(0.0, min(1.0, distance)))
    print(json.dumps({"pairwise_mfcc_cosine_distances": distances}, indent=2))
    worst = max(distances) if distances else 0.0
    print(f"\nDRIFT SCORE (0 = identical voice): {worst:.4f}")
    print(f"threshold 0.15 -> {'PASS' if worst <= 0.15 else 'FAIL (the voice changes between calls)'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
