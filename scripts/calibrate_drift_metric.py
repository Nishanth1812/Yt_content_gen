"""Calibrate the voice-drift metric against known ground truth.

Question: does the drift score measure the VOICE, or does it just measure that
two clips contain different words?

Ground truth groups:
  A  one file split in half          -> same voice, same content   (MUST be low)
  B  three calls of identical text   -> same content, voice unknown (undecided)
  C  windows of ONE call             -> same voice, different words (MUST be low)
  D  separate calls of different sentences -> different voice AND content (MUST be high)

A metric that cannot separate A and C is measuring content, not timbre.
"""
from __future__ import annotations

import os
import sys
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

import librosa
import soundfile as sf

PROBE = Path(os.environ.get("TEMP", ".")) / "tts_probe"
OUT = ROOT / "output" / "voice_probe"


def load(path: Path, sr: int = 22050) -> np.ndarray:
    data, _ = librosa.load(str(path), sr=sr, mono=True)
    return data


def mfcc_cosine(a: np.ndarray, b: np.ndarray) -> float:
    from scipy.spatial.distance import cosine

    def feats(y):
        m = librosa.feature.mfcc(y=y, sr=22050, n_mfcc=20, hop_length=512, n_fft=1024)
        m = m - m.mean(axis=1, keepdims=True)
        return m

    fa, fb = feats(a), feats(b)
    frames = min(fa.shape[1], fb.shape[1])
    return float(np.clip(cosine(fa[:, :frames].ravel(), fb[:, :frames].ravel()), 0.0, 1.0))


def ltas_distance(a: np.ndarray, b: np.ndarray) -> float:
    """Log-spectral distance between the long-term average spectra."""
    def ltas(y):
        spec = np.abs(librosa.stft(y, n_fft=2048, hop_length=512))
        mean = spec.mean(axis=1)
        mean = mean / (np.linalg.norm(mean) + 1e-9)
        return np.log(mean + 1e-9)

    n = min(len(a), len(b))
    x, y = ltas(a[:n]), ltas(b[:n])
    return float(np.sqrt(np.mean((x - y) ** 2)))


def f0_distance(a: np.ndarray, b: np.ndarray) -> float:
    """Absolute difference between the median fundamental frequencies, in semitones."""
    def median_f0(y):
        f0 = librosa.yin(y, fmin=60, fmax=400, sr=22050, frame_length=2048)
        voiced = f0[(f0 > 0) & (f0 < 400)]
        return float(np.median(voiced)) if len(voiced) else 0.0

    ma, mb = median_f0(a), median_f0(b)
    if ma <= 0 or mb <= 0:
        return 0.0
    return float(abs(12 * np.log2(ma / mb)))


def report(name: str, pairs: list[tuple[Path, Path]]) -> None:
    if not pairs:
        print(f"  {name}: no pairs")
        return
    mc = [mfcc_cosine(load(x), load(y)) for x, y in pairs]
    lt = [ltas_distance(load(x), load(y)) for x, y in pairs]
    f0 = [f0_distance(load(x), load(y)) for x, y in pairs]
    print(
        f"  {name:<46} n={len(pairs):<2} "
        f"mfcc_cos max={max(mc):.3f} mean={np.mean(mc):.3f} | "
        f"ltas max={max(lt):.3f} mean={np.mean(lt):.3f} | "
        f"f0_semitones max={max(f0):.2f} mean={np.mean(f0):.2f}"
    )


def main() -> int:
    groups: dict[str, list[Path]] = {}

    single = OUT / "single.wav"
    if single.is_file():
        data = load(single)
        half = len(data) // 2
        a = OUT / "grpA_0.wav"
        b = OUT / "grpA_1.wav"
        sf.write(str(a), data[:half], 22050, subtype="PCM_16")
        sf.write(str(b), data[half:], 22050, subtype="PCM_16")
        groups["A_same_file_halves"] = [a, b]

        windows = sorted(OUT.glob("single_w*.wav"))
        groups["C_windows_of_one_call"] = windows

    segs = sorted(OUT.glob("seg*.wav"))
    groups["D_separate_calls"] = segs

    calls = sorted(PROBE.glob("call*_norm.wav")) or sorted(PROBE.glob("call*.wav"))
    groups["B_identical_text_separate_calls"] = calls

    print("\ngroup sizes:", {k: len(v) for k, v in groups.items()})
    print()
    for name, paths in groups.items():
        pairs = [(paths[i], paths[j]) for i in range(len(paths)) for j in range(i + 1, len(paths))]
        report(name, pairs)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
